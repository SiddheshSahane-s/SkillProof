"""Business logic for the evidence module.

Assessments (MCQ + coding + proctoring signals), GitHub OAuth/commit analysis,
and certificate/project uploads with metadata extraction and skill matching.
"""

import ast
import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlparse

import requests
from werkzeug.utils import secure_filename

from app.extensions import db
from app.evidence.models import Evidence
from app.integrity.models import IntegrityFlag
from app.skills.models import Skill, UserSkill

PASS_SCORE_THRESHOLD = 70.0
ASSESSMENT_DURATION_SECONDS = 600
MAX_TAB_WARNINGS = 1  # 1st tab switch warns; 2nd skips attempt
ALLOWED_CERT_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".txt", ".md"}
MAX_CERT_BYTES = 5 * 1024 * 1024

_GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

_DOMAIN_QUESTION_TEMPLATES = {
    "Data": [
        {
            "id": "q1",
            "prompt": "Which clause filters grouped aggregate rows after GROUP BY?",
            "options": ["WHERE", "HAVING", "ORDER BY", "DISTINCT"],
            "answer_index": 1,
        },
        {
            "id": "q2",
            "prompt": "Which metric is least sensitive to extreme outliers?",
            "options": ["Mean", "Median", "Range", "Variance"],
            "answer_index": 1,
        },
        {
            "id": "q3",
            "prompt": "What does an INNER JOIN return?",
            "options": [
                "All rows from both tables",
                "Only rows with matching keys in both tables",
                "Only unmatched rows from the left table",
                "Cartesian product regardless of condition",
            ],
            "answer_index": 1,
        },
    ],
    "AI/ML": [
        {
            "id": "q1",
            "prompt": "Why do we split data into train, validation, and test sets?",
            "options": [
                "To increase training loss",
                "To tune hyperparameters without leaking final test evaluation",
                "To remove all features",
                "To guarantee zero bias",
            ],
            "answer_index": 1,
        },
        {
            "id": "q2",
            "prompt": "Which metric balances precision and recall via harmonic mean?",
            "options": ["Accuracy", "R-squared", "F1 score", "MSE"],
            "answer_index": 2,
        },
        {
            "id": "q3",
            "prompt": "What does L2 regularization penalize?",
            "options": [
                "Large squared weight magnitudes",
                "Dataset row count",
                "Batch size",
                "Learning rate schedule",
            ],
            "answer_index": 0,
        },
    ],
    "DevOps": [
        {
            "id": "q1",
            "prompt": "Why use multi-stage Docker builds?",
            "options": [
                "To disable caching",
                "To keep final runtime images minimal by excluding build tools",
                "To run multiple kernels",
                "To bypass healthchecks",
            ],
            "answer_index": 1,
        },
        {
            "id": "q2",
            "prompt": "Which Linux command inspects running processes or ports?",
            "options": ["chmod", "ps / ss", "mkdir", "echo"],
            "answer_index": 1,
        },
        {
            "id": "q3",
            "prompt": "What is the purpose of a container readiness/health check?",
            "options": [
                "Verify the service is healthy before routing traffic",
                "Delete database volumes",
                "Store plaintext secrets",
                "Disable TLS",
            ],
            "answer_index": 0,
        },
    ],
}

_DEFAULT_QUESTIONS = [
    {
        "id": "q1",
        "prompt": "Why separate business logic into services rather than keeping it inside HTTP routes?",
        "options": [
            "To duplicate validation in every template",
            "To make logic unit-testable and reusable across web routes and background jobs",
            "To bypass CSRF protection",
            "To avoid database transactions",
        ],
        "answer_index": 1,
    },
    {
        "id": "q2",
        "prompt": "Which practice best prevents regressions after refactoring a function?",
        "options": [
            "Removing assertions",
            "Automated deterministic unit tests covering edge cases",
            "Disabling logging",
            "Skipping input validation",
        ],
        "answer_index": 1,
    },
    {
        "id": "q3",
        "prompt": "What should an HTTP handler return when a user lacks permission for a resource?",
        "options": ["200 OK", "403 Forbidden", "500 Internal Server Error", "304 Not Modified"],
        "answer_index": 1,
    },
]


def get_assessment_for_skill(skill_id: int) -> dict | None:
    """Return timed MCQ + coding assessment spec for a skill."""
    skill = db.session.get(Skill, skill_id)
    if skill is None:
        return None

    questions = _DOMAIN_QUESTION_TEMPLATES.get(skill.domain, _DEFAULT_QUESTIONS)
    coding_task = {
        "prompt": (
            f"Write a clean function `solve(items)` for {skill.name} that accepts a list of "
            "numbers and returns the count of positive numbers (greater than 0)."
        ),
        "starter_code": "def solve(items):\n    # return count of positive numbers\n    return 0\n",
        "required_keywords": ["def solve", "return"],
    }
    return {
        "skill_id": skill.id,
        "skill_name": skill.name,
        "domain": skill.domain,
        "duration_seconds": ASSESSMENT_DURATION_SECONDS,
        "pass_score": PASS_SCORE_THRESHOLD,
        "questions": questions,
        "coding_task": coding_task,
    }


def evaluate_coding_submission(code: str) -> dict:
    """Deterministically check syntax and required structure of a coding answer."""
    cleaned = (code or "").strip()
    if not cleaned:
        return {"passed": False, "score": 0.0, "reason": "No code submitted."}

    try:
        tree = ast.parse(cleaned)
    except SyntaxError as exc:
        return {"passed": False, "score": 0.0, "reason": f"SyntaxError: {exc.msg}"}

    func_defs = [
        node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
    ]
    has_solve = any(fn.name == "solve" for fn in func_defs)
    has_return = any(isinstance(node, ast.Return) for node in ast.walk(tree))
    has_branch_or_loop = any(
        isinstance(node, (ast.For, ast.While, ast.ListComp, ast.GeneratorExp, ast.If))
        for node in ast.walk(tree)
    )

    if not has_solve or not has_return:
        return {
            "passed": False,
            "score": 10.0,
            "reason": "Define `solve(items)` with a `return` statement.",
        }

    # Check safe AST execution without builtins like open/exec/import
    forbidden = (ast.Import, ast.ImportFrom)
    if any(isinstance(node, forbidden) for node in ast.walk(tree)):
        return {
            "passed": False,
            "score": 0.0,
            "reason": "Imports are not allowed in this task.",
        }

    if not has_branch_or_loop:
        return {
            "passed": False,
            "score": 15.0,
            "reason": "Implement filtering/counting logic inside `solve`.",
        }

    safe_globals = {
        "__builtins__": {
            "len": len,
            "sum": sum,
            "range": range,
            "int": int,
            "float": float,
            "list": list,
        }
    }
    local_ns: dict = {}
    try:
        exec(compile(tree, "<assessment>", "exec"), safe_globals, local_ns)
        solve_fn = local_ns.get("solve")
        if callable(solve_fn):
            cases = [
                ([-2, 0, 1, 5], 2),
                ([], 0),
                ([3, 4, 5], 3),
                ([-1, -5], 0),
            ]
            passed_cases = sum(1 for inp, exp in cases if solve_fn(inp) == exp)
            if passed_cases == len(cases):
                return {
                    "passed": True,
                    "score": 40.0,
                    "reason": "All 4 coding test cases passed.",
                }
            return {
                "passed": False,
                "score": round(40.0 * passed_cases / len(cases), 2),
                "reason": f"Passed {passed_cases}/{len(cases)} coding test cases.",
            }
    except Exception as exc:
        return {
            "passed": False,
            "score": 10.0,
            "reason": f"Runtime error during test cases: {exc}",
        }

    return {"passed": False, "score": 0.0, "reason": "Could not evaluate `solve`."}


def record_assessment_event(
    state: dict | None, event_type: str, value=None
) -> dict:
    """Update assessment proctoring state and return warning/skip guidance."""
    current = dict(state or {})
    tab_changes = int(current.get("tab_changes", 0))
    multi_face_events = int(current.get("multi_face_events", 0))
    zero_face_events = int(current.get("zero_face_events", 0))
    webcam_opted_in = bool(current.get("webcam_opted_in", False))

    warning = None
    should_skip = False

    if event_type == "tab_change":
        tab_changes += 1
        if tab_changes == 1:
            warning = (
                "Tab switch detected (1/1 warning). Another tab switch will skip this attempt without penalty."
            )
        elif tab_changes > MAX_TAB_WARNINGS:
            should_skip = True
            warning = (
                "Multiple tab switches detected. Attempt ended (not accepted; no penalty, retry allowed)."
            )
    elif event_type == "webcam_opt_in":
        webcam_opted_in = bool(value)
    elif event_type == "face_count":
        try:
            count = int(value)
        except (TypeError, ValueError):
            count = 1
        if count > 1:
            multi_face_events += 1
            warning = "Multiple faces detected in frame."
        elif count == 0:
            zero_face_events += 1

    updated = {
        "tab_changes": tab_changes,
        "multi_face_events": multi_face_events,
        "zero_face_events": zero_face_events,
        "webcam_opted_in": webcam_opted_in,
        "should_skip": should_skip,
    }
    return {
        "state": updated,
        "warning": warning,
        "should_skip": should_skip,
    }


def submit_assessment(
    user_id: int,
    skill_id: int,
    *,
    mcq_answers: dict[str, int] | None = None,
    coding_answer: str = "",
    proctoring_state: dict | None = None,
    skipped: bool = False,
) -> dict:
    """Grade MCQ + coding tasks, apply proctoring rules, and persist Evidence."""
    spec = get_assessment_for_skill(skill_id)
    if spec is None:
        raise ValueError("Skill not found.")

    if db.session.get(UserSkill, (user_id, skill_id)) is None:
        db.session.add(UserSkill(user_id=user_id, skill_id=skill_id, status="unverified"))
        db.session.flush()

    mcq_answers = mcq_answers or {}
    questions = spec["questions"]
    correct_mcqs = 0
    for q in questions:
        chosen = mcq_answers.get(q["id"])
        if chosen is not None and int(chosen) == q["answer_index"]:
            correct_mcqs += 1

    mcq_score = round((correct_mcqs / len(questions)) * 60.0, 2) if questions else 0.0
    coding_result = evaluate_coding_submission(coding_answer)
    total_score = round(mcq_score + coding_result["score"], 2)

    state = proctoring_state or {}
    tab_changes = int(state.get("tab_changes", 0))
    multi_face_events = int(state.get("multi_face_events", 0))

    flagged_reasons = []
    if skipped or tab_changes > MAX_TAB_WARNINGS or state.get("should_skip"):
        flagged_reasons.append(("tab_switch", 0.9, {"tab_changes": tab_changes, "skipped": True}))
    if multi_face_events >= 2:
        flagged_reasons.append(
            ("webcam_face_count", 0.85, {"multi_face_events": multi_face_events})
        )

    accepted = (not flagged_reasons) and (total_score >= PASS_SCORE_THRESHOLD)

    evidence = Evidence(
        user_id=user_id,
        skill_id=skill_id,
        type="assessment",
        payload={
            "mcq_correct": correct_mcqs,
            "mcq_total": len(questions),
            "mcq_score": mcq_score,
            "coding_score": coding_result["score"],
            "coding_reason": coding_result["reason"],
            "total_score": total_score,
            "tab_changes": tab_changes,
            "multi_face_events": multi_face_events,
            "skipped": bool(skipped or state.get("should_skip")),
        },
        accepted=accepted,
    )
    db.session.add(evidence)
    db.session.flush()

    for check_type, confidence, details in flagged_reasons:
        db.session.add(
            IntegrityFlag(
                evidence_id=evidence.id,
                check_type=check_type,
                confidence=confidence,
                details=details,
            )
        )

    db.session.commit()

    from app.skills.services import transition_skill_status

    transition = transition_skill_status(
        user_id, skill_id, trigger_evidence=evidence
    )
    from app.scoring.services import award_points_for_evidence

    points_result = award_points_for_evidence(evidence.id)
    return {
        "evidence_id": evidence.id,
        "accepted": accepted,
        "score": total_score,
        "mcq_score": mcq_score,
        "coding_score": coding_result["score"],
        "coding_reason": coding_result["reason"],
        "flagged": bool(flagged_reasons),
        "retry_allowed": True,
        "status_transition": transition,
        "points_award": points_result,
    }


def build_github_oauth_url(client_id: str, redirect_uri: str, state: str) -> str:
    """Construct the GitHub OAuth authorize URL."""
    params = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": "read:user public_repo",
            "state": state,
        }
    )
    return f"https://github.com/login/oauth/authorize?{params}"


def exchange_github_code(
    client_id: str, client_secret: str, code: str, redirect_uri: str
) -> str | None:
    """Exchange a GitHub OAuth code for an access token."""
    resp = requests.post(
        "https://github.com/login/oauth/access_token",
        headers={"Accept": "application/json"},
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "redirect_uri": redirect_uri,
        },
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json().get("access_token")


def fetch_github_user(token: str) -> str | None:
    """Fetch the authenticated GitHub user's login handle."""
    resp = requests.get(
        "https://api.github.com/user",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json().get("login")


def fetch_github_repos(github_login: str, token: str | None = None) -> list[dict]:
    """List public repositories for a GitHub user (or authenticated user)."""
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
        url = "https://api.github.com/user/repos?sort=updated&per_page=30"
    else:
        url = f"https://api.github.com/users/{github_login}/repos?sort=updated&per_page=30"

    resp = requests.get(url, headers=headers, timeout=10)
    resp.raise_for_status()
    repos = []
    for item in resp.json():
        repos.append(
            {
                "full_name": item.get("full_name"),
                "name": item.get("name"),
                "language": item.get("language"),
                "html_url": item.get("html_url"),
                "fork": bool(item.get("fork", False)),
            }
        )
    return repos


def fetch_repo_commits(repo_full_name: str, token: str | None = None) -> list[dict]:
    """Fetch recent commits for owner/repo from the GitHub REST API."""
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    url = f"https://api.github.com/repos/{repo_full_name}/commits?per_page=50"
    resp = requests.get(url, headers=headers, timeout=10)
    resp.raise_for_status()

    commits = []
    for item in resp.json():
        commit_obj = item.get("commit", {})
        author_meta = commit_obj.get("author") or {}
        gh_author = item.get("author") or {}
        stats = item.get("stats") or {}
        commits.append(
            {
                "sha": item.get("sha"),
                "author_login": gh_author.get("login") or author_meta.get("name") or "",
                "timestamp": author_meta.get("date"),
                "changes": int(stats.get("total") or 1),
            }
        )
    return commits


def analyze_github_commits(commits: list[dict], expected_owner: str) -> dict:
    """Deterministically compute commit count, time spread, largest share, and ownership."""
    if not commits:
        return {
            "commit_count": 0,
            "time_spread_days": 0.0,
            "largest_commit_share": 1.0,
            "ownership_ratio": 0.0,
            "flags": [
                {
                    "check_type": "commit_analysis",
                    "confidence": 0.9,
                    "details": {"reason": "No commits found in repository."},
                }
            ],
        }

    timestamps: list[datetime] = []
    changes_list: list[int] = []
    owner_matches = 0
    expected_lower = (expected_owner or "").strip().lower()

    for c in commits:
        ts_raw = c.get("timestamp")
        if ts_raw:
            try:
                parsed = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                timestamps.append(parsed)
            except ValueError:
                pass
        changes = max(1, int(c.get("changes", 1)))
        changes_list.append(changes)
        author_login = str(c.get("author_login") or "").strip().lower()
        if expected_lower and author_login == expected_lower:
            owner_matches += 1

    commit_count = len(commits)
    if len(timestamps) >= 2:
        spread_seconds = (max(timestamps) - min(timestamps)).total_seconds()
        time_spread_days = round(spread_seconds / 86400.0, 2)
    else:
        time_spread_days = 0.0

    total_changes = sum(changes_list) or 1
    largest_commit_share = round(max(changes_list) / total_changes, 4)
    ownership_ratio = round(owner_matches / commit_count, 4) if expected_lower else 0.0

    flags = []
    if ownership_ratio < 0.5:
        flags.append(
            {
                "check_type": "ownership_check",
                "confidence": 0.85,
                "details": {
                    "ownership_ratio": ownership_ratio,
                    "expected_owner": expected_owner,
                    "reason": "Fewer than 50% of analyzed commits match your GitHub handle.",
                },
            }
        )
    if commit_count < 3 or time_spread_days < 1.0 or largest_commit_share > 0.85:
        flags.append(
            {
                "check_type": "commit_analysis",
                "confidence": 0.78,
                "details": {
                    "commit_count": commit_count,
                    "time_spread_days": time_spread_days,
                    "largest_commit_share": largest_commit_share,
                    "reason": "Commit history shows low count, short time spread, or single-commit dominance.",
                },
            }
        )

    return {
        "commit_count": commit_count,
        "time_spread_days": time_spread_days,
        "largest_commit_share": largest_commit_share,
        "ownership_ratio": ownership_ratio,
        "flags": flags,
    }


def submit_github_evidence(
    user_id: int,
    skill_id: int,
    *,
    repo_full_name: str,
    github_login: str,
    token: str | None = None,
    commits_override: list[dict] | None = None,
    viva_passed: bool = False,
) -> tuple[dict | None, str | None]:
    """Analyze a GitHub repository's commits and ownership and persist Evidence."""
    skill = db.session.get(Skill, skill_id)
    if skill is None:
        return None, "Selected skill does not exist."

    repo_clean = (repo_full_name or "").strip()
    if not _GITHUB_REPO_RE.match(repo_clean):
        return None, "Repository must be formatted as 'owner/repo'."

    login_clean = (github_login or "").strip()
    if not login_clean:
        return None, "Connect a GitHub handle before submitting a repository."

    if db.session.get(UserSkill, (user_id, skill_id)) is None:
        db.session.add(UserSkill(user_id=user_id, skill_id=skill_id, status="unverified"))
        db.session.flush()

    if commits_override is not None:
        commits = commits_override
    else:
        try:
            commits = fetch_repo_commits(repo_clean, token=token)
        except requests.RequestException as exc:
            return None, f"Could not fetch repository commits from GitHub: {exc}"

    analysis = analyze_github_commits(commits, expected_owner=login_clean)
    flags = analysis["flags"]
    accepted = len(flags) == 0

    evidence = Evidence(
        user_id=user_id,
        skill_id=skill_id,
        type="github",
        payload={
            "repo_url": f"https://github.com/{repo_clean}",
            "repo_full_name": repo_clean,
            "github_login": login_clean,
            "commit_count": analysis["commit_count"],
            "time_spread_days": analysis["time_spread_days"],
            "largest_commit_share": analysis["largest_commit_share"],
            "ownership_ratio": analysis["ownership_ratio"],
            "viva_passed": bool(viva_passed),
        },
        accepted=accepted,
    )
    db.session.add(evidence)
    db.session.flush()

    for flag in flags:
        db.session.add(
            IntegrityFlag(
                evidence_id=evidence.id,
                check_type=flag["check_type"],
                confidence=flag["confidence"],
                details=flag["details"],
            )
        )

    db.session.commit()
    from app.skills.services import transition_skill_status

    transition = transition_skill_status(
        user_id, skill_id, trigger_evidence=evidence, passed_viva=viva_passed
    )
    from app.scoring.services import award_points_for_evidence

    points_result = award_points_for_evidence(evidence.id)
    return {
        "evidence_id": evidence.id,
        "accepted": accepted,
        "analysis": analysis,
        "status_transition": transition,
        "points_award": points_result,
    }, None


def _extract_text_from_file(file_path: Path, ext: str) -> str:
    if ext in (".txt", ".md"):
        return file_path.read_text(encoding="utf-8", errors="ignore")[:8000]
    if ext == ".pdf":
        try:
            from PyPDF2 import PdfReader

            reader = PdfReader(str(file_path))
            chunks = [page.extract_text() or "" for page in reader.pages[:5]]
            return "\n".join(chunks)[:8000]
        except Exception:
            return ""
    return ""


def _match_text_to_skills(text: str) -> list[dict]:
    """Match extracted certificate/project text to ontology skills."""
    from app.gap_engine.services import extract_skills_from_jd, map_term_to_skill

    terms = extract_skills_from_jd(text, use_llm=False)
    matched: dict[int, dict] = {}
    for term in terms:
        mapped = map_term_to_skill(term)
        if mapped is None:
            continue
        prev = matched.get(mapped["skill_id"])
        if prev is None or mapped["confidence"] > prev["confidence"]:
            matched[mapped["skill_id"]] = mapped
    return sorted(matched.values(), key=lambda m: -m["confidence"])


def submit_certificate_evidence(
    user_id: int,
    skill_id: int,
    *,
    file_storage=None,
    title: str = "",
    issuer: str = "",
    notes: str = "",
    upload_root: Path | str | None = None,
) -> tuple[dict | None, str | None]:
    """Validate uploaded certificate, extract metadata, match skills, and persist Evidence."""
    skill = db.session.get(Skill, skill_id)
    if skill is None:
        return None, "Selected skill does not exist."

    if file_storage is None or not getattr(file_storage, "filename", ""):
        return None, "Certificate file is required."

    safe_name = secure_filename(file_storage.filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_CERT_EXTENSIONS:
        return None, f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_CERT_EXTENSIONS))}."

    raw_bytes = file_storage.read()
    if not raw_bytes:
        return None, "Uploaded file is empty."
    if len(raw_bytes) > MAX_CERT_BYTES:
        return None, "Certificate file exceeds 5 MB limit."
    if not _validate_file_magic_bytes(raw_bytes, ext):
        return None, f"File contents do not match expected '{ext}' format."

    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    root = Path(upload_root) if upload_root else Path("instance") / "uploads"
    user_dir = root / str(user_id)
    user_dir.mkdir(parents=True, exist_ok=True)
    saved_path = user_dir / f"{sha256_hex[:12]}_{safe_name}"
    saved_path.write_bytes(raw_bytes)

    extracted_text = _extract_text_from_file(saved_path, ext)
    combined_text = f"Required skills: {title}. Issuer: {issuer}. {notes}. {extracted_text}"
    matched_skills = _match_text_to_skills(combined_text)

    if db.session.get(UserSkill, (user_id, skill_id)) is None:
        db.session.add(UserSkill(user_id=user_id, skill_id=skill_id, status="unverified"))
        db.session.flush()

    certificate_id = f"cert:{sha256_hex[:16]}"
    evidence = Evidence(
        user_id=user_id,
        skill_id=skill_id,
        type="certificate",
        payload={
            "certificate_id": certificate_id,
            "filename": safe_name,
            "extension": ext,
            "size_bytes": len(raw_bytes),
            "sha256": sha256_hex,
            "title": title.strip(),
            "issuer": issuer.strip(),
            "matched_skills": matched_skills,
        },
        accepted=True,
    )
    db.session.add(evidence)
    db.session.commit()

    from app.skills.services import transition_skill_status

    transition = transition_skill_status(
        user_id, skill_id, trigger_evidence=evidence
    )
    from app.scoring.services import award_points_for_evidence

    points_result = award_points_for_evidence(evidence.id)
    return {
        "evidence_id": evidence.id,
        "accepted": True,
        "matched_skills": matched_skills,
        "metadata": {
            "filename": safe_name,
            "size_bytes": len(raw_bytes),
            "sha256": sha256_hex,
        },
        "status_transition": transition,
        "points_award": points_result,
    }, None


def _is_valid_http_url(url: str) -> bool:
    if not url:
        return True
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def submit_project_evidence(
    user_id: int,
    skill_id: int,
    *,
    title: str,
    description: str,
    project_url: str = "",
    viva_passed: bool = False,
) -> tuple[dict | None, str | None]:
    """Validate a manual project submission, match skills, and persist Evidence."""
    skill = db.session.get(Skill, skill_id)
    if skill is None:
        return None, "Selected skill does not exist."

    clean_title = (title or "").strip()
    clean_desc = (description or "").strip()
    clean_url = (project_url or "").strip()

    if len(clean_title) < 3:
        return None, "Project title must be at least 3 characters."
    if len(clean_desc) < 20:
        return None, "Project description must be at least 20 characters."
    if not _is_valid_http_url(clean_url):
        return None, "Project URL must start with http:// or https://."

    matched_skills = _match_text_to_skills(f"Required skills: {clean_title}. {clean_desc}")

    if db.session.get(UserSkill, (user_id, skill_id)) is None:
        db.session.add(UserSkill(user_id=user_id, skill_id=skill_id, status="unverified"))
        db.session.flush()

    evidence = Evidence(
        user_id=user_id,
        skill_id=skill_id,
        type="project",
        payload={
            "title": clean_title,
            "description": clean_desc,
            "project_url": clean_url or f"project:{clean_title.lower()}",
            "matched_skills": matched_skills,
            "viva_passed": bool(viva_passed),
        },
        accepted=True,
    )
    db.session.add(evidence)
    db.session.commit()

    from app.skills.services import transition_skill_status

    transition = transition_skill_status(
        user_id, skill_id, trigger_evidence=evidence, passed_viva=viva_passed
    )
    from app.scoring.services import award_points_for_evidence

    points_result = award_points_for_evidence(evidence.id)
    return {
        "evidence_id": evidence.id,
        "accepted": True,
        "matched_skills": matched_skills,
        "status_transition": transition,
        "points_award": points_result,
    }, None


def _validate_file_magic_bytes(raw_bytes: bytes, ext: str) -> bool:
    """Verify file header bytes match the declared upload extension."""
    if ext == ".pdf":
        return raw_bytes.startswith(b"%PDF-")
    if ext == ".png":
        return raw_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return raw_bytes.startswith(b"\xff\xd8\xff")
    if ext in (".txt", ".md"):
        try:
            raw_bytes.decode("utf-8")
            return True
        except UnicodeDecodeError:
            return False
    return False


def _upload_serializer():
    from flask import current_app, has_app_context
    from itsdangerous import URLSafeTimedSerializer

    key = "dev-insecure-secret-key-change-me"
    if has_app_context():
        key = current_app.config.get("SECRET_KEY") or key
    return URLSafeTimedSerializer(key, salt="skillproof-signed-upload-v1")


def generate_signed_upload_token(
    user_id: int,
    filename: str,
    *,
    action: str = "upload",
) -> tuple[str | None, str | None]:
    """Generate a time-limited signed token for direct upload or file access."""
    safe_name = secure_filename(filename or "")
    ext = Path(safe_name).suffix.lower()
    if not safe_name or ext not in ALLOWED_CERT_EXTENSIONS:
        return None, f"Unsupported or empty filename. Allowed: {', '.join(sorted(ALLOWED_CERT_EXTENSIONS))}."

    token = _upload_serializer().dumps(
        {"user_id": int(user_id), "filename": safe_name, "action": action}
    )
    return token, None


def verify_signed_upload_token(
    token: str,
    *,
    max_age: int = 900,
) -> dict | None:
    """Verify a signed upload/download token within max_age seconds."""
    from itsdangerous import BadSignature, SignatureExpired

    if not token:
        return None
    try:
        payload = _upload_serializer().loads(token, max_age=max_age)
        if not isinstance(payload, dict) or "user_id" not in payload or "filename" not in payload:
            return None
        return payload
    except (BadSignature, SignatureExpired):
        return None


def purge_expired_snapshots(
    snapshot_dir: Path | str,
    *,
    retention_seconds: int = 300,
    now_ts: float | None = None,
) -> int:
    """Delete temporary proctoring snapshots older than retention_seconds."""
    import time

    root = Path(snapshot_dir)
    if not root.exists():
        return 0

    cutoff = (now_ts if now_ts is not None else time.time()) - max(0, int(retention_seconds))
    deleted = 0
    for item in root.rglob("*"):
        if item.is_file() and item.stat().st_mtime <= cutoff:
            item.unlink(missing_ok=True)
            deleted += 1
    return deleted
