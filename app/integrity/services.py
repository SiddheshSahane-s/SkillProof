"""Business logic for the integrity module.

Winnowing code similarity vs other students and reference snippets,
non-punitive AI-use confidence indicators, async pipeline orchestration,
and 3-question repo-grounded viva generation and scoring.
"""

import ast
import hashlib
import json
import math
import os
import re
import statistics
import uuid
from datetime import datetime, timezone

from flask import current_app, has_app_context

from app.evidence.models import Evidence
from app.extensions import db
from app.integrity.models import IntegrityFlag

HIGH_CONFIDENCE_THRESHOLD = 0.70
SIMILARITY_FLAG_THRESHOLD = 0.70
AI_STYLE_FLAG_THRESHOLD = 0.72
VIVA_PASS_SCORE = 60.0

# Small reference set of common tutorial/boilerplate solutions for similarity checks.
REFERENCE_SNIPPETS = {
    "tutorial_flask_crud": (
        "from flask import Flask, jsonify, request\n"
        "app = Flask(__name__)\n"
        "@app.route('/items', methods=['GET', 'POST'])\n"
        "def items():\n"
        "    if request.method == 'POST':\n"
        "        return jsonify(request.get_json()), 201\n"
        "    return jsonify([])\n"
    ),
    "tutorial_positive_count": (
        "def solve(items):\n"
        "    count = 0\n"
        "    for item in items:\n"
        "        if item > 0:\n"
        "            count += 1\n"
        "    return count\n"
    ),
    "tutorial_binary_search": (
        "def binary_search(arr, target):\n"
        "    left, right = 0, len(arr) - 1\n"
        "    while left <= right:\n"
        "        mid = (left + right) // 2\n"
        "        if arr[mid] == target:\n"
        "            return mid\n"
        "        if arr[mid] < target:\n"
        "            left = mid + 1\n"
        "        else:\n"
        "            right = mid - 1\n"
        "    return -1\n"
    ),
}

_AI_BOILERPLATE_PHRASES = (
    "here is",
    "sure, let's",
    "certainly",
    "as requested",
    "below is an example",
    "this function initializes",
    "helper function to",
    "importantly",
    "in summary",
)

# In-memory task status fallback for local SQLite mode without Redis/Celery worker.
_LOCAL_TASK_RESULTS: dict[str, dict] = {}


def normalize_code_for_fingerprint(code: str) -> str:
    """Strip comments and normalize whitespace for robust fingerprinting."""
    no_hash_comments = re.sub(r"#.*", "", code or "")
    no_slash_comments = re.sub(r"//.*", "", no_hash_comments)
    no_block_comments = re.sub(r"/\*.*?\*/", "", no_slash_comments, flags=re.DOTALL)
    compact = re.sub(r"\s+", "", no_block_comments.lower())
    return compact


def winnow_fingerprints(text: str, k: int = 12, window: int = 6) -> list[str]:
    """Compute sorted deterministic winnowing fingerprints (MOSS-style)."""
    normalized = normalize_code_for_fingerprint(text)
    if not normalized:
        return []
    if len(normalized) <= k:
        digest = hashlib.blake2b(normalized.encode("utf-8"), digest_size=8).hexdigest()
        return [digest]

    kgrams = [
        hashlib.blake2b(normalized[i : i + k].encode("utf-8"), digest_size=8).hexdigest()
        for i in range(len(normalized) - k + 1)
    ]
    if len(kgrams) <= window:
        return sorted({min(kgrams)})

    selected: set[str] = set()
    for i in range(len(kgrams) - window + 1):
        selected.add(min(kgrams[i : i + window]))
    return sorted(selected)


def fingerprint_similarity(fp_a: set[str], fp_b: set[str]) -> float:
    """Compute overlap similarity between two fingerprint sets."""
    if not fp_a or not fp_b:
        return 0.0
    intersection = len(fp_a & fp_b)
    union = len(fp_a | fp_b)
    jaccard = intersection / union if union else 0.0
    containment = intersection / min(len(fp_a), len(fp_b))
    return round(max(jaccard, 0.85 * containment), 4)


def _extract_code_corpus(evidence: Evidence, files: dict[str, str] | None = None) -> dict[str, str]:
    payload = evidence.payload or {}
    if files:
        return {str(k): str(v) for k, v in files.items() if str(v).strip()}
    stored_files = payload.get("files")
    if isinstance(stored_files, dict) and stored_files:
        return {str(k): str(v) for k, v in stored_files.items() if str(v).strip()}
    fallback_parts = {}
    if payload.get("code"):
        fallback_parts["submission.py"] = str(payload["code"])
    elif payload.get("description"):
        fallback_parts["README.md"] = str(payload["description"])
    return fallback_parts


def check_code_similarity(
    evidence: Evidence,
    files: dict[str, str] | None = None,
) -> dict:
    """Compare submission winnowing fingerprints against other students and reference set."""
    corpus = _extract_code_corpus(evidence, files=files)
    combined_code = "\n".join(corpus.values())
    student_fp = set(winnow_fingerprints(combined_code))

    if not student_fp:
        return {
            "check_type": "similarity_check",
            "confidence": 0.0,
            "fingerprints": [],
            "details": {
                "max_similarity": 0.0,
                "matched_source": None,
                "disclaimer": "Similarity check skipped (no code corpus supplied).",
            },
        }

    max_sim = 0.0
    matched_source = None

    for ref_name, ref_code in REFERENCE_SNIPPETS.items():
        ref_fp = set(winnow_fingerprints(ref_code))
        sim = fingerprint_similarity(student_fp, ref_fp)
        if sim > max_sim:
            max_sim = sim
            matched_source = f"reference:{ref_name}"

    other_rows = Evidence.query.filter(
        Evidence.user_id != evidence.user_id,
        Evidence.id != evidence.id,
    ).all()
    for other in other_rows:
        other_payload = other.payload or {}
        other_fp_list = other_payload.get("fingerprints")
        if not other_fp_list:
            other_corpus = _extract_code_corpus(other)
            if other_corpus:
                other_fp_list = winnow_fingerprints("\n".join(other_corpus.values()))
        if not other_fp_list:
            continue
        sim = fingerprint_similarity(student_fp, set(other_fp_list))
        if sim > max_sim:
            max_sim = sim
            matched_source = f"student_evidence:{other.id}"

    return {
        "check_type": "similarity_check",
        "confidence": round(max_sim, 4),
        "fingerprints": sorted(student_fp),
        "details": {
            "max_similarity": round(max_sim, 4),
            "matched_source": matched_source,
            "disclaimer": "Similarity indicator only; not a verdict.",
        },
    }


def check_ai_style_indicators(files: dict[str, str] | None) -> dict:
    """Compute non-verdict AI-use / style-uniformity confidence indicator (0.0 - 1.0)."""
    if not files:
        return {
            "check_type": "ai_style_indicator",
            "confidence": 0.0,
            "details": {
                "is_verdict": False,
                "label": "Confidence indicator only (never a verdict; no code corpus supplied).",
            },
        }

    text = "\n".join(files.values())
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 4:
        return {
            "check_type": "ai_style_indicator",
            "confidence": 0.1,
            "details": {
                "is_verdict": False,
                "label": "Confidence indicator only (insufficient lines for style analysis).",
            },
        }

    lower_text = text.lower()
    boilerplate_hits = sum(1 for phrase in _AI_BOILERPLATE_PHRASES if phrase in lower_text)
    comment_lines = sum(
        1 for ln in lines if ln.lstrip().startswith(("#", "//", "/*", "*"))
    )
    comment_ratio = comment_lines / len(lines)

    lengths = [len(ln.strip()) for ln in lines]
    mean_len = statistics.mean(lengths) or 1.0
    stdev_len = statistics.pstdev(lengths)
    cv_len = stdev_len / mean_len

    # High comment density + boilerplate phrases + uniform line lengths raise confidence,
    # strictly calibrated as an uncertain indicator rather than a binary verdict.
    phrase_score = min(0.45, boilerplate_hits * 0.15)
    comment_score = min(0.35, max(0.0, (comment_ratio - 0.25) * 0.9))
    uniformity_score = 0.25 if cv_len < 0.28 and len(lines) >= 8 else 0.0
    confidence = round(min(0.95, phrase_score + comment_score + uniformity_score), 4)

    return {
        "check_type": "ai_style_indicator",
        "confidence": confidence,
        "details": {
            "is_verdict": False,
            "boilerplate_hits": boilerplate_hits,
            "comment_ratio": round(comment_ratio, 4),
            "line_length_cv": round(cv_len, 4),
            "label": "Confidence indicator only (never a verdict; false positives possible).",
        },
    }


def run_integrity_pipeline(
    evidence_id: int,
    *,
    files: dict[str, str] | None = None,
) -> dict:
    """Run similarity, commit, and AI-style checks; high confidence => accepted=False."""
    evidence = db.session.get(Evidence, evidence_id)
    if evidence is None:
        raise ValueError("Evidence record not found.")

    payload = dict(evidence.payload or {})
    if files:
        payload["files"] = {str(k): str(v) for k, v in files.items()}

    corpus = _extract_code_corpus(evidence, files=files)
    sim_result = check_code_similarity(evidence, files=corpus)
    if sim_result["fingerprints"]:
        payload["fingerprints"] = sim_result["fingerprints"]

    ai_result = check_ai_style_indicators(corpus)

    checks = [
        {
            "check_type": sim_result["check_type"],
            "confidence": sim_result["confidence"],
            "details": sim_result["details"],
        },
        {
            "check_type": ai_result["check_type"],
            "confidence": ai_result["confidence"],
            "details": ai_result["details"],
        },
    ]

    if evidence.type == "github" and payload.get("commits"):
        from app.evidence.services import analyze_github_commits

        commit_analysis = analyze_github_commits(
            payload["commits"], expected_owner=payload.get("github_login", "")
        )
        for cflag in commit_analysis["flags"]:
            checks.append(cflag)

    flags_to_store = []
    for chk in checks:
        if (
            (chk["check_type"] == "similarity_check" and chk["confidence"] >= SIMILARITY_FLAG_THRESHOLD)
            or (chk["check_type"] == "ai_style_indicator" and chk["confidence"] >= AI_STYLE_FLAG_THRESHOLD)
            or (chk["check_type"] in ("ownership_check", "commit_analysis") and chk["confidence"] >= HIGH_CONFIDENCE_THRESHOLD)
        ):
            flags_to_store.append(chk)

    combined_confidence = max((c["confidence"] for c in checks), default=0.0)
    high_confidence = bool(flags_to_store) or combined_confidence >= HIGH_CONFIDENCE_THRESHOLD

    # Replace any prior automated flags on this evidence for clean idempotent re-checks
    IntegrityFlag.query.filter_by(evidence_id=evidence.id).delete()
    for chk in flags_to_store:
        db.session.add(
            IntegrityFlag(
                evidence_id=evidence.id,
                check_type=chk["check_type"],
                confidence=chk["confidence"],
                details=chk["details"],
            )
        )

    evidence.accepted = not high_confidence
    payload["integrity_checked_at"] = datetime.now(timezone.utc).isoformat()
    payload["combined_confidence"] = round(combined_confidence, 4)
    evidence.payload = payload
    db.session.commit()

    from app.skills.services import transition_skill_status

    transition = transition_skill_status(
        evidence.user_id,
        evidence.skill_id,
        trigger_evidence=evidence,
        passed_viva=bool(payload.get("viva_passed", False)),
    )
    from app.scoring.services import award_points_for_evidence

    points_result = award_points_for_evidence(evidence.id)

    return {
        "evidence_id": evidence.id,
        "accepted": evidence.accepted,
        "combined_confidence": round(combined_confidence, 4),
        "flagged": high_confidence,
        "flags": flags_to_store,
        "checks": checks,
        "retry_allowed": True,
        "viva_available": True,
        "status_transition": transition,
        "points_award": points_result,
    }


def enqueue_integrity_check(
    evidence_id: int,
    *,
    files: dict[str, str] | None = None,
) -> dict:
    """Dispatch integrity pipeline via Celery when broker is active, else run locally."""
    broker_url = ""
    if has_app_context():
        broker_url = current_app.config.get("CELERY_BROKER_URL", "") or ""

    if broker_url.startswith("redis://"):
        try:
            from app.tasks.integrity_tasks import run_integrity_check_task

            async_res = run_integrity_check_task.delay(evidence_id, files=files)
            return {
                "task_id": async_res.id,
                "state": "PENDING",
                "mode": "celery",
            }
        except Exception:
            pass

    task_id = f"local-{uuid.uuid4().hex[:12]}"
    result = run_integrity_pipeline(evidence_id, files=files)
    _LOCAL_TASK_RESULTS[task_id] = {
        "task_id": task_id,
        "state": "SUCCESS",
        "result": result,
    }
    return {
        "task_id": task_id,
        "state": "SUCCESS",
        "mode": "local",
        "result": result,
    }


def get_task_status(task_id: str) -> dict:
    """Poll status of a local or Celery background integrity task."""
    if task_id in _LOCAL_TASK_RESULTS:
        return _LOCAL_TASK_RESULTS[task_id]

    try:
        from app.extensions import celery

        if hasattr(celery, "AsyncResult"):
            async_res = celery.AsyncResult(task_id)
            payload = {
                "task_id": task_id,
                "state": async_res.state,
            }
            if async_res.ready():
                payload["result"] = async_res.result
            return payload
    except Exception:
        pass

    return {"task_id": task_id, "state": "UNKNOWN", "result": None}


def _extract_symbols_from_files(files: dict[str, str]) -> list[str]:
    symbols: list[str] = []
    for fname, content in files.items():
        if fname.endswith(".py"):
            try:
                tree = ast.parse(content)
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                        symbols.append(node.name)
            except SyntaxError:
                pass
        for match in re.findall(r"\b(?:def|class|function)\s+([A-Za-z_][A-Za-z0-9_]*)", content):
            if match not in symbols:
                symbols.append(match)
    return symbols[:10]


def generate_viva_questions(
    user_id: int,
    evidence_id: int,
    *,
    repo_files: dict[str, str] | None = None,
    use_llm: bool = True,
) -> tuple[dict | None, str | None]:
    """Generate 3 viva questions grounded in the student's own repository/project."""
    evidence = db.session.get(Evidence, evidence_id)
    if evidence is None or evidence.user_id != user_id:
        return None, "Evidence record not found."

    payload = dict(evidence.payload or {})
    if repo_files:
        payload["files"] = {str(k): str(v) for k, v in repo_files.items()}

    corpus = _extract_code_corpus(evidence, files=repo_files)
    file_names = list(corpus.keys()) or [payload.get("repo_full_name") or payload.get("title") or "submission"]
    symbols = _extract_symbols_from_files(corpus)

    questions = None
    if use_llm and corpus:
        from app.llm_client import chat_completion

        snippet_summary = "\n\n".join(
            f"File: {fname}\n{content[:1200]}"
            for fname, content in list(corpus.items())[:4]
        )
        content = chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Generate exactly 3 concise viva questions grounded in the student's files. "
                        'Return strictly JSON: {"questions": [{"id": "v1", "question": "...", "expected_keywords": ["k1", "k2"]}]}.'
                    ),
                },
                {"role": "user", "content": snippet_summary},
            ],
            temperature=0.2,
            json_mode=True,
        )
        if content:
            try:
                parsed = json.loads(content)
                raw_qs = parsed.get("questions", [])
                if isinstance(raw_qs, list) and len(raw_qs) == 3:
                    questions = [
                        {
                            "id": f"v{idx + 1}",
                            "question": str(item["question"]).strip(),
                            "expected_keywords": [
                                str(k).lower().strip()
                                for k in item.get("expected_keywords", [])
                                if str(k).strip()
                            ],
                        }
                        for idx, item in enumerate(raw_qs)
                    ]
            except Exception:
                questions = None

    if questions is None:
        primary_file = file_names[0]
        primary_symbol = symbols[0] if symbols else "the main entry function"
        secondary_symbol = symbols[1] if len(symbols) > 1 else "error handling and state flow"

        context_tokens = re.findall(r"[a-zA-Z_]{4,}", " ".join(corpus.values()).lower())
        freq: dict[str, int] = {}
        for tok in context_tokens:
            if tok not in ("return", "import", "from", "class", "true", "false", "none", "self"):
                freq[tok] = freq.get(tok, 0) + 1
        top_terms = [
            term for term, _ in sorted(freq.items(), key=lambda kv: -kv[1])[:6]
        ] or ["input", "output", "validation"]

        questions = [
            {
                "id": "v1",
                "question": (
                    f"In `{primary_file}`, walk through what `{primary_symbol}` receives, "
                    "transforms, and returns."
                ),
                "expected_keywords": list(
                    {primary_symbol.lower(), primary_file.lower().split(".")[0], *top_terms[:3]}
                ),
            },
            {
                "id": "v2",
                "question": (
                    f"How does your implementation handle edge cases or invalid inputs around `{secondary_symbol}`?"
                ),
                "expected_keywords": list(
                    {"error", "invalid", "empty", "check", "edge", "handle", *top_terms[:3]}
                ),
            },
            {
                "id": "v3",
                "question": (
                    f"Why did you structure `{primary_file}` this way, and what trade-off or test verifies it works?"
                ),
                "expected_keywords": list(
                    {"test", "because", "verify", "structure", "performance", "clean", *top_terms[:3]}
                ),
            },
        ]

    payload["viva_questions"] = questions
    evidence.payload = payload
    db.session.commit()
    return {
        "evidence_id": evidence.id,
        "questions": [
            {"id": q["id"], "question": q["question"]} for q in questions
        ],
    }, None


def submit_viva_answers(
    user_id: int,
    evidence_id: int,
    answers: dict[str, str],
) -> tuple[dict | None, str | None]:
    """Score the student's 3 viva answers; passing flips rejected evidence to accepted."""
    evidence = db.session.get(Evidence, evidence_id)
    if evidence is None or evidence.user_id != user_id:
        return None, "Evidence record not found."

    payload = dict(evidence.payload or {})
    questions = payload.get("viva_questions")
    if not questions:
        generated, err = generate_viva_questions(user_id, evidence_id, use_llm=False)
        if err:
            return None, err
        evidence = db.session.get(Evidence, evidence_id)
        payload = dict(evidence.payload or {})
        questions = payload.get("viva_questions", [])

    per_question = []
    total_points = 0.0
    max_per_q = 100.0 / len(questions) if questions else 100.0

    for q in questions:
        ans = str((answers or {}).get(q["id"]) or "").strip()
        words = re.findall(r"[a-zA-Z0-9_]+", ans.lower())
        expected_kw = [kw.lower() for kw in q.get("expected_keywords", [])]
        matched_kw = [kw for kw in expected_kw if kw in ans.lower()]

        length_score = min(0.5, len(words) / 20.0)
        keyword_score = 0.5 if matched_kw else (0.25 if len(words) >= 8 else 0.0)
        q_fraction = min(1.0, length_score + keyword_score) if len(words) >= 4 else 0.0
        q_score = round(max_per_q * q_fraction, 2)
        total_points += q_score
        per_question.append(
            {
                "id": q["id"],
                "score": q_score,
                "matched_keywords": matched_kw,
            }
        )

    final_score = round(total_points, 2)
    viva_passed = final_score >= VIVA_PASS_SCORE

    payload["viva_score"] = final_score
    payload["viva_passed"] = viva_passed
    payload["viva_answers"] = {q["id"]: str((answers or {}).get(q["id"]) or "") for q in questions}
    if viva_passed:
        evidence.accepted = True
    evidence.payload = payload
    db.session.commit()

    from app.skills.services import transition_skill_status

    transition = transition_skill_status(
        user_id,
        evidence.skill_id,
        trigger_evidence=evidence,
        passed_viva=viva_passed,
    )
    from app.scoring.services import award_points_for_evidence

    points_result = award_points_for_evidence(evidence.id)

    return {
        "evidence_id": evidence.id,
        "viva_score": final_score,
        "viva_passed": viva_passed,
        "accepted": evidence.accepted,
        "per_question": per_question,
        "retry_allowed": True,
        "status_transition": transition,
        "points_award": points_result,
    }, None


def get_student_integrity_flags(user_id: int) -> list[dict]:
    """List integrity flags and evidence acceptance statuses for a student."""
    evidences = (
        Evidence.query.filter_by(user_id=user_id)
        .order_by(Evidence.created_at.desc(), Evidence.id.desc())
        .all()
    )
    items = []
    for ev in evidences:
        flags = (
            IntegrityFlag.query.filter_by(evidence_id=ev.id)
            .order_by(IntegrityFlag.confidence.desc())
            .all()
        )
        payload = ev.payload or {}
        items.append(
            {
                "evidence_id": ev.id,
                "skill_id": ev.skill_id,
                "type": ev.type,
                "accepted": ev.accepted,
                "viva_passed": bool(payload.get("viva_passed", False)),
                "status_message": (
                    "Accepted"
                    if ev.accepted
                    else "Not accepted (no points, status unchanged; retry or viva allowed)"
                ),
                "flags": [
                    {
                        "id": f.id,
                        "check_type": f.check_type,
                        "confidence": f.confidence,
                        "details": f.details,
                    }
                    for f in flags
                ],
            }
        )
    return items
