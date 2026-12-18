"""Business logic for the gap_engine module.

Job description ingestion, structured skill extraction, alias + embedding
ontology mapping, deterministic skill demand computation, and evaluation.
"""

import csv
import hashlib
import json
import math
import os
import re
from pathlib import Path

from flask import current_app, has_app_context
from sqlalchemy import func

from app.extensions import db
from app.gap_engine.models import Job, JobSkill
from app.skills.models import Skill, SkillAlias

DEFAULT_JDS_CSV_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "job_descriptions.csv"
)
DEFAULT_LABELLED_JDS_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "labelled_jds.json"
)

EMBEDDING_DIM = 384
LOW_CONFIDENCE_THRESHOLD = 0.65
MIN_EMBEDDING_SIMILARITY = 0.35

_CLAUSE_HINT_RE = re.compile(
    r"(?:required(?:\s+skills|\s+experience)?\s*(?:includes|:)|"
    r"skills\s*:|technologies\s*:|must\s+have\s*:)\s*([^.!\n]+)",
    re.IGNORECASE,
)


_STOPWORDS = frozenset({"a", "an", "and", "for", "in", "of", "on", "or", "the", "to", "with"})


def compute_text_embedding(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """Compute a deterministic L2-normalized 384-d embedding for a skill or term."""
    vec = [0.0] * dim
    cleaned = re.sub(r"\s+", " ", text.lower().strip())
    if not cleaned:
        return vec

    tokens = [
        tok for tok in re.findall(r"[a-z0-9+#.]+", cleaned) if tok not in _STOPWORDS
    ]
    if not tokens:
        tokens = re.findall(r"[a-z0-9+#.]+", cleaned)
    features: list[tuple[str, float]] = []

    for tok in tokens:
        features.append((f"tok:{tok}", 2.2))
        if len(tok) >= 3:
            padded = f"^{tok}$"
            for n in (3, 4):
                if len(padded) >= n:
                    for i in range(len(padded) - n + 1):
                        features.append((f"ng:{padded[i : i + n]}", 0.7))

    for i in range(len(tokens) - 1):
        features.append((f"bi:{tokens[i]}_{tokens[i + 1]}", 1.5))

    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        h = int.from_bytes(digest, "little")
        idx = h % dim
        sign = 1.0 if ((h >> 8) & 1) == 0 else -1.0
        vec[idx] += sign * weight

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [round(v / norm, 6) for v in vec]
    return vec


def cosine_similarity(vec_a: list[float] | None, vec_b: list[float] | None) -> float:
    """Compute cosine similarity clamped to [0.0, 1.0]."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    sim = dot / (norm_a * norm_b)
    return max(0.0, min(1.0, sim))


def ensure_skill_embeddings() -> int:
    """Populate missing Skill.embedding vectors deterministically."""
    skills = Skill.query.all()
    updated = 0
    for skill in skills:
        if not skill.embedding:
            alias_text = " ".join(alias.alias for alias in skill.aliases)
            skill.embedding = compute_text_embedding(f"{skill.name} {alias_text}")
            updated += 1
    if updated:
        db.session.commit()
    return updated


def _build_alias_lookup() -> tuple[dict[str, Skill], list[tuple[str, re.Pattern[str]]]]:
    """Build exact lowercase lookup and boundary-safe patterns from skills & aliases."""
    lookup: dict[str, Skill] = {}
    skills = Skill.query.all()
    for skill in skills:
        lookup[skill.name.lower()] = skill
        for alias in skill.aliases:
            lookup.setdefault(alias.alias.lower(), skill)

    patterns: list[tuple[str, re.Pattern[str]]] = []
    for surface in sorted(lookup.keys(), key=len, reverse=True):
        escaped = re.escape(surface)
        pattern = re.compile(rf"(?<![a-z0-9+#]){escaped}(?![a-z0-9+#])", re.IGNORECASE)
        patterns.append((surface, pattern))
    return lookup, patterns


def _extract_skills_rule_based(
    raw_text: str,
    alias_patterns: list[tuple[str, re.Pattern[str]]] | None = None,
) -> list[str]:
    """Extract candidate skill terms from JD text deterministically."""
    if alias_patterns is None:
        _, alias_patterns = _build_alias_lookup()

    found: list[str] = []
    seen_lower: set[str] = set()

    for match in _CLAUSE_HINT_RE.finditer(raw_text):
        clause = match.group(1)
        parts = re.split(r",|\band\b|\bor\b|/|;", clause, flags=re.IGNORECASE)
        for part in parts:
            term = re.sub(r"^(?:with|in|using|on|such\s+as)\s+", "", part.strip(), flags=re.IGNORECASE)
            term = term.strip(" .:-")
            if 2 <= len(term) <= 60 and term.lower() not in seen_lower:
                found.append(term)
                seen_lower.add(term.lower())

    for surface, pattern in alias_patterns:
        if pattern.search(raw_text) and surface not in seen_lower:
            found.append(surface)
            seen_lower.add(surface)

    return found


def extract_skills_from_jd(
    raw_text: str,
    *,
    use_llm: bool = True,
    alias_patterns: list[tuple[str, re.Pattern[str]]] | None = None,
) -> list[str]:
    """Extract skills as structured JSON list using LLM when configured, else fallback."""
    if use_llm:
        from app.llm_client import chat_completion

        content = chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Extract technical skills from the job description. "
                        'Return strictly JSON: {"skills": ["skill1", "skill2"]}.'
                    ),
                },
                {"role": "user", "content": raw_text},
            ],
            temperature=0,
            json_mode=True,
        )
        if content:
            try:
                payload = json.loads(content)
                skills = payload.get("skills", [])
                if isinstance(skills, list):
                    cleaned = [str(item).strip() for item in skills if str(item).strip()]
                    if cleaned:
                        return cleaned
            except Exception:
                pass

    return _extract_skills_rule_based(raw_text, alias_patterns=alias_patterns)


def map_term_to_skill(
    term: str,
    *,
    alias_lookup: dict[str, Skill] | None = None,
    skills: list[Skill] | None = None,
    low_confidence_threshold: float = LOW_CONFIDENCE_THRESHOLD,
    min_similarity: float = MIN_EMBEDDING_SIMILARITY,
) -> dict | None:
    """Map an extracted term to a Skill ID: alias match first, then embedding similarity."""
    cleaned = term.strip()
    if not cleaned:
        return None

    if alias_lookup is None:
        alias_lookup, _ = _build_alias_lookup()

    exact = alias_lookup.get(cleaned.lower())
    if exact is not None:
        return {
            "skill_id": exact.id,
            "skill_name": exact.name,
            "confidence": 1.0,
            "low_confidence": False,
            "match_method": "alias",
        }

    if skills is None:
        skills = Skill.query.all()

    term_vec = compute_text_embedding(cleaned)
    best_skill = None
    best_sim = 0.0
    for skill in skills:
        skill_vec = skill.embedding or compute_text_embedding(skill.name)
        name_vec = compute_text_embedding(skill.name)
        sim = max(
            cosine_similarity(term_vec, skill_vec),
            cosine_similarity(term_vec, name_vec),
        )
        if sim > best_sim:
            best_sim = sim
            best_skill = skill

    if best_skill is None or best_sim < min_similarity:
        return None

    confidence = round(best_sim, 4)
    return {
        "skill_id": best_skill.id,
        "skill_name": best_skill.name,
        "confidence": confidence,
        "low_confidence": confidence < low_confidence_threshold,
        "match_method": "embedding",
    }


def load_jobs_from_csv(csv_path: Path | str | None = None) -> dict[str, int]:
    """Idempotently load job descriptions from CSV into the jobs table."""
    path = Path(csv_path) if csv_path else DEFAULT_JDS_CSV_PATH
    existing_keys = {
        (job.title, job.domain, job.raw_text) for job in Job.query.all()
    }

    created = 0
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            title = row["title"].strip()
            domain = row["domain"].strip()
            source = (row.get("source") or "").strip() or None
            raw_text = row["raw_text"].strip()
            key = (title, domain, raw_text)
            if key not in existing_keys:
                db.session.add(
                    Job(title=title, domain=domain, source=source, raw_text=raw_text)
                )
                existing_keys.add(key)
                created += 1

    db.session.commit()
    return {"jobs_created": created, "total_jobs": len(existing_keys)}


def process_job_skills(
    job: Job,
    *,
    use_llm: bool = True,
    alias_lookup: dict[str, Skill] | None = None,
    alias_patterns: list[tuple[str, re.Pattern[str]]] | None = None,
    skills: list[Skill] | None = None,
) -> list[dict]:
    """Extract and map skills for a single Job and persist JobSkill rows."""
    if alias_lookup is None or alias_patterns is None:
        alias_lookup, alias_patterns = _build_alias_lookup()
    if skills is None:
        skills = Skill.query.all()

    terms = extract_skills_from_jd(
        job.raw_text, use_llm=use_llm, alias_patterns=alias_patterns
    )
    best_by_skill: dict[int, dict] = {}

    for term in terms:
        mapped = map_term_to_skill(
            term, alias_lookup=alias_lookup, skills=skills
        )
        if mapped is None:
            continue
        skill_id = mapped["skill_id"]
        prev = best_by_skill.get(skill_id)
        if prev is None or mapped["confidence"] > prev["confidence"]:
            best_by_skill[skill_id] = mapped

    existing_rows = {
        row.skill_id: row
        for row in JobSkill.query.filter_by(job_id=job.id).all()
    }
    for skill_id, item in best_by_skill.items():
        row = existing_rows.get(skill_id)
        if row is None:
            db.session.add(
                JobSkill(
                    job_id=job.id,
                    skill_id=skill_id,
                    confidence=item["confidence"],
                )
            )
        else:
            row.confidence = item["confidence"]

    return list(best_by_skill.values())


def run_jd_pipeline(
    csv_path: Path | str | None = None,
    *,
    use_llm: bool = True,
) -> dict[str, int]:
    """Load JDs, compute missing skill embeddings, and extract/map job_skills."""
    embeddings_updated = ensure_skill_embeddings()
    load_summary = load_jobs_from_csv(csv_path)

    alias_lookup, alias_patterns = _build_alias_lookup()
    skills = Skill.query.all()
    jobs = Job.query.all()

    total_links = 0
    low_confidence_links = 0
    for job in jobs:
        mapped_items = process_job_skills(
            job,
            use_llm=use_llm,
            alias_lookup=alias_lookup,
            alias_patterns=alias_patterns,
            skills=skills,
        )
        total_links += len(mapped_items)
        low_confidence_links += sum(1 for item in mapped_items if item["low_confidence"])

    db.session.commit()
    return {
        "embeddings_updated": embeddings_updated,
        "jobs_created": load_summary["jobs_created"],
        "total_jobs": load_summary["total_jobs"],
        "job_skill_links": total_links,
        "low_confidence_links": low_confidence_links,
    }


_ROLE_SYNONYMS = {
    "ml": ["machine", "learning"],
    "ai": ["ai", "llm", "machine", "learning"],
    "sde": ["backend", "full", "stack", "engineer"],
    "swe": ["backend", "full", "stack", "engineer"],
    "software": ["backend", "full", "stack", "engineer"],
    "web": ["full", "stack", "frontend", "backend"],
    "frontend": ["full", "stack"],
    "fullstack": ["full", "stack"],
    "cloud": ["devops"],
    "sre": ["devops"],
    "analytics": ["data", "analyst"],
    "analyst": ["data", "analyst"],
    "scientist": ["machine", "learning", "data"],
    # Backend tech stack terms map to Backend Engineer rather than ML/Data
    "python": ["backend"],
    "django": ["backend"],
    "flask": ["backend"],
    "fastapi": ["backend"],
    "java": ["backend"],
    "go": ["backend"],
    "golang": ["backend"],
    "node": ["backend"],
    "nodejs": ["backend"],
    "express": ["backend"],
    "postgresql": ["backend"],
    "postgres": ["backend"],
    "redis": ["backend"],
    "api": ["backend"],
    "apis": ["backend"],
    "rest": ["backend"],
    # Frontend / web stack terms map to Full Stack Developer
    "react": ["full", "stack"],
    "nextjs": ["full", "stack"],
    "typescript": ["full", "stack"],
    "javascript": ["full", "stack"],
    "html": ["full", "stack"],
    "css": ["full", "stack"],
    "tailwind": ["full", "stack"],
    # DevOps / infra terms map to DevOps Engineer
    "docker": ["devops"],
    "kubernetes": ["devops"],
    "k8s": ["devops"],
    "aws": ["devops"],
    "linux": ["devops"],
    "cicd": ["devops"],
    # Data stack terms map to Data Analyst
    "pandas": ["data", "analyst"],
    "numpy": ["data", "analyst"],
    "etl": ["data", "analyst"],
    "sql": ["data", "analyst"],
    "bi": ["data", "analyst"],
    # AI/ML stack terms map to ML / AI Engineer
    "pytorch": ["machine", "learning"],
    "scikit": ["machine", "learning"],
    "sklearn": ["machine", "learning"],
    "deep": ["machine", "learning"],
    "llm": ["ai", "application"],
    "llms": ["ai", "application"],
    "rag": ["ai", "application"],
    "nlp": ["ai", "application"],
    "transformers": ["ai", "application"],
    "genai": ["ai", "application"],
    "prompt": ["ai", "application"],
}

_GENERIC_ROLE_STOPWORDS = {
    "developer", "engineer", "role", "job", "intern", "junior",
    "senior", "associate", "lead", "specialist", "programmer", "architect",
}


def _find_named_skill_ids_in_role(needle: str, search_tokens: set[str]) -> set[int]:
    """Return skill IDs explicitly named inside a custom role title."""
    matched_skill_ids: set[int] = set()
    if not search_tokens:
        return matched_skill_ids
    for skill in Skill.query.all():
        sname = skill.name.lower()
        if sname in needle or any(tok == sname for tok in search_tokens):
            matched_skill_ids.add(skill.id)
    for alias in SkillAlias.query.all():
        al = alias.alias.lower()
        if al in search_tokens or (len(al) >= 3 and re.search(rf"\b{re.escape(al)}\b", needle)):
            matched_skill_ids.add(alias.skill_id)
    return matched_skill_ids


def _narrow_jobs_by_named_skills(jobs: list[Job], skill_ids: set[int]) -> list[Job]:
    """Prefer subset of matched jobs that actually require the explicitly named skill(s)."""
    if not jobs or not skill_ids:
        return jobs
    candidate_ids = [job.id for job in jobs]
    job_ids_with_skill = {
        row.job_id
        for row in JobSkill.query.filter(
            JobSkill.job_id.in_(candidate_ids),
            JobSkill.skill_id.in_(skill_ids),
        ).all()
    }
    narrowed = [job for job in jobs if job.id in job_ids_with_skill]
    return narrowed or jobs


def _resolve_jobs_for_role(role_or_domain: str | None) -> list[Job]:
    """Deterministically resolve Job rows matching exact title/domain or semantic/skill tokens."""
    if not role_or_domain or not role_or_domain.strip():
        return Job.query.all()

    needle = role_or_domain.strip().lower()
    exact_matches = Job.query.filter(
        (func.lower(Job.title).contains(needle))
        | (func.lower(Job.domain) == needle)
    ).all()
    if exact_matches:
        return exact_matches

    all_jobs = Job.query.all()
    if not all_jobs:
        return []

    raw_tokens = [tok for tok in re.findall(r"[a-z0-9+#]+", needle) if len(tok) >= 2]
    search_tokens = {t for t in raw_tokens if t not in _GENERIC_ROLE_STOPWORDS}
    named_skill_ids = _find_named_skill_ids_in_role(needle, search_tokens)

    expanded_tokens: set[str] = set()
    for tok in raw_tokens:
        if tok in _ROLE_SYNONYMS:
            expanded_tokens.update(_ROLE_SYNONYMS[tok])
        if tok not in _GENERIC_ROLE_STOPWORDS:
            expanded_tokens.add(tok)

    # 1) Match by meaningful title/domain token overlap (e.g., "ml engineer", "python developer" -> Backend)
    if expanded_tokens:
        scored: list[tuple[int, Job]] = []
        for job in all_jobs:
            title_tokens = set(re.findall(r"[a-z0-9+#]+", f"{job.title} {job.domain}".lower()))
            overlap = len(expanded_tokens & title_tokens)
            if overlap > 0:
                scored.append((overlap, job))
        if scored:
            max_overlap = max(score for score, _ in scored)
            top_jobs = [job for score, job in scored if score == max_overlap]
            return _narrow_jobs_by_named_skills(top_jobs, named_skill_ids)

    # 2) Match jobs requiring skills named in the target role, keeping only the top aligned role track
    if named_skill_ids:
        job_ids_with_skill = {
            row.job_id
            for row in JobSkill.query.filter(JobSkill.skill_id.in_(named_skill_ids)).all()
        }
        skill_jobs = [job for job in all_jobs if job.id in job_ids_with_skill]
        if skill_jobs:
            title_counts: dict[str, int] = {}
            for job in skill_jobs:
                title_counts[job.title] = title_counts.get(job.title, 0) + 1
            best_title = max(title_counts, key=lambda t: (title_counts[t], t))
            return [job for job in skill_jobs if job.title == best_title]

    # 3) Final fallback: benchmark against all available market jobs
    return all_jobs


def compute_skill_demand(
    role_or_domain: str | None = None,
    *,
    min_confidence: float = 0.0,
) -> list[dict]:
    """Compute deterministic demand(skill, role) = jobs_with_skill / jobs_for_role."""
    matched_jobs = _resolve_jobs_for_role(role_or_domain)
    jobs_for_role = len(matched_jobs)
    if jobs_for_role == 0:
        return []

    job_ids = [job.id for job in matched_jobs]
    rows = (
        db.session.query(
            Skill.id,
            Skill.name,
            Skill.domain,
            func.count(func.distinct(JobSkill.job_id)).label("jobs_with_skill"),
        )
        .join(JobSkill, JobSkill.skill_id == Skill.id)
        .filter(JobSkill.job_id.in_(job_ids), JobSkill.confidence >= min_confidence)
        .group_by(Skill.id, Skill.name, Skill.domain)
        .all()
    )

    results = []
    for skill_id, skill_name, skill_domain, jobs_with_skill in rows:
        demand = jobs_with_skill / jobs_for_role
        results.append(
            {
                "skill_id": skill_id,
                "skill_name": skill_name,
                "domain": skill_domain,
                "jobs_with_skill": int(jobs_with_skill),
                "jobs_for_role": jobs_for_role,
                "demand": round(demand, 4),
                "demand_pct": round(demand * 100.0, 2),
            }
        )

    results.sort(key=lambda item: (-item["demand"], item["skill_name"]))
    return results


def evaluate_extraction_pipeline(
    labelled_path: Path | str | None = None,
    *,
    use_llm: bool = False,
    min_confidence: float = 0.5,
) -> dict:
    """Evaluate extraction + ontology mapping precision/recall on hand-labelled JDs."""
    path = Path(labelled_path) if labelled_path else DEFAULT_LABELLED_JDS_PATH
    dataset = json.loads(path.read_text(encoding="utf-8"))

    ensure_skill_embeddings()
    alias_lookup, alias_patterns = _build_alias_lookup()
    skills = Skill.query.all()

    total_tp = 0
    total_fp = 0
    total_fn = 0
    exact_match_jds = 0
    low_confidence_predictions = 0

    for item in dataset:
        expected = set(item["expected_skills"])
        terms = extract_skills_from_jd(
            item["raw_text"], use_llm=use_llm, alias_patterns=alias_patterns
        )
        predicted: set[str] = set()
        for term in terms:
            mapped = map_term_to_skill(
                term, alias_lookup=alias_lookup, skills=skills
            )
            if mapped is None:
                continue
            if mapped["low_confidence"]:
                low_confidence_predictions += 1
            if mapped["confidence"] >= min_confidence:
                predicted.add(mapped["skill_name"])

        tp = len(expected & predicted)
        fp = len(predicted - expected)
        fn = len(expected - predicted)
        total_tp += tp
        total_fp += fp
        total_fn += fn
        if expected == predicted:
            exact_match_jds += 1

    precision = total_tp / (total_tp + total_fp) if (total_tp + total_fp) else 0.0
    recall = total_tp / (total_tp + total_fn) if (total_tp + total_fn) else 0.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if (precision + recall)
        else 0.0
    )

    return {
        "jds_evaluated": len(dataset),
        "true_positives": total_tp,
        "false_positives": total_fp,
        "false_negatives": total_fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "exact_match_jds": exact_match_jds,
        "low_confidence_predictions": low_confidence_predictions,
    }


_SUGGESTED_PROJECTS = {
    "SQL": {
        "title": "Cohort Retention & Funnel SQL Analytics",
        "summary": "Write window-function and CTE queries on an orders/events schema to compute weekly cohort retention and conversion funnels.",
        "deliverable": "SQL script + documented query plan and sample output report.",
    },
    "Python": {
        "title": "CLI Data Pipeline & Unit-Tested Toolkit",
        "summary": "Build a modular Python package with clean functions, type hints, error handling, and automated unit tests.",
        "deliverable": "GitHub repository with pytest/unittest suite and README.",
    },
    "Statistics": {
        "title": "A/B Experiment Significance Analyzer",
        "summary": "Implement confidence intervals, hypothesis testing, and outlier-robust metrics on synthetic product experiment data.",
        "deliverable": "Reproducible notebook or Python module with statistical validation.",
    },
    "Machine Learning": {
        "title": "End-to-End Tabular Evaluation Pipeline",
        "summary": "Train baseline and tuned classifiers with train/val/test splits, cross-validation, and precision/recall error analysis.",
        "deliverable": "Reproducible repository reporting held-out metrics without data leakage.",
    },
    "Docker": {
        "title": "Multi-Stage Containerized Web Service",
        "summary": "Package a Flask API + database stack using a slim multi-stage Dockerfile, Compose healthchecks, and non-root execution.",
        "deliverable": "Dockerfile, docker-compose.yml, and verified healthcheck run.",
    },
    "Linux": {
        "title": "Process & Log Diagnostics Automation Script",
        "summary": "Create a shell utility monitoring disk, memory, ports, and service logs with safe exit codes.",
        "deliverable": "Executable script tested in Linux container or shell.",
    },
    "Flask": {
        "title": "Blueprint REST API with Thin Routes",
        "summary": "Build an authenticated Flask app factory project separating HTTP routes from unit-tested service functions.",
        "deliverable": "GitHub repo with integration tests and schema migrations.",
    },
    "PostgreSQL": {
        "title": "Indexed Relational Schema & Query Profiler",
        "summary": "Design normalized tables, foreign-key constraints, and composite indexes validated with EXPLAIN ANALYZE.",
        "deliverable": "Schema DDL, seed script, and benchmark summary.",
    },
    "Pandas": {
        "title": "Automated Data Cleaning & Aggregation Engine",
        "summary": "Transform messy CSV datasets into validated summary tables with missing-value rules and unit tests.",
        "deliverable": "Python module + sample input/output fixtures.",
    },
    "REST APIs": {
        "title": "Versioned JSON API with Validation & Rate Limits",
        "summary": "Implement CRUD endpoints with strict input validation, proper HTTP status codes, and contract tests.",
        "deliverable": "API specification + automated endpoint test suite.",
    },
}


def get_available_roles() -> list[str]:
    """Return distinct job titles present in the jobs table."""
    rows = db.session.query(Job.title).distinct().order_by(Job.title.asc()).all()
    return [row[0] for row in rows if row[0]]


def _suggest_project_for_skill(skill_name: str, domain: str) -> dict:
    if skill_name in _SUGGESTED_PROJECTS:
        return dict(_SUGGESTED_PROJECTS[skill_name])
    return {
        "title": f"{skill_name} Verified Mini-Project ({domain})",
        "summary": (
            f"Build and test a focused {skill_name} project with clear README, "
            "edge-case handling, and automated tests to unlock Evidence-backed verification."
        ),
        "deliverable": f"Public repository demonstrating practical {skill_name} mastery.",
    }


def topological_order_gaps(
    gap_items: list[dict],
    prereqs_by_skill: dict[int, list[int]],
) -> list[dict]:
    """Order gap skills respecting prerequisite DAG, breaking ties by gap desc."""
    import heapq

    by_id = {item["skill_id"]: item for item in gap_items if item["gap"] > 0}
    if not by_id:
        return []

    in_degree: dict[int, int] = {sid: 0 for sid in by_id}
    dependents: dict[int, list[int]] = {sid: [] for sid in by_id}

    for sid in by_id:
        for prereq_id in prereqs_by_skill.get(sid, []):
            if prereq_id in by_id and prereq_id != sid:
                in_degree[sid] += 1
                dependents[prereq_id].append(sid)

    heap: list[tuple[float, str, int]] = []
    for sid, deg in in_degree.items():
        if deg == 0:
            item = by_id[sid]
            heapq.heappush(heap, (-item["gap"], item["skill_name"], sid))

    ordered: list[dict] = []
    visited: set[int] = set()
    while heap:
        _neg_gap, _name, sid = heapq.heappop(heap)
        if sid in visited:
            continue
        visited.add(sid)
        item = dict(by_id[sid])
        item["learning_step"] = len(ordered) + 1
        ordered.append(item)

        for dep_id in dependents.get(sid, []):
            in_degree[dep_id] -= 1
            if in_degree[dep_id] == 0:
                dep_item = by_id[dep_id]
                heapq.heappush(heap, (-dep_item["gap"], dep_item["skill_name"], dep_id))

    # Safety fallback in case of unexpected cycle in external test data
    if len(ordered) < len(by_id):
        remaining = [
            by_id[sid] for sid in by_id if sid not in visited
        ]
        remaining.sort(key=lambda it: (-it["gap"], it["skill_name"]))
        for item in remaining:
            copy_item = dict(item)
            copy_item["learning_step"] = len(ordered) + 1
            ordered.append(copy_item)

    return ordered


def compute_role_gap_report(user_id: int, role: str) -> dict:
    """Compute deterministic skill gaps, role_fit %, and topological learning order.

    Formulas:
      gap(s)   = demand(s) * (1 - verified_level(s))
      role_fit = 1 - sum(gap) / sum(demand)
    Unverified skills have verified_level = 0.0 (verified skills only).
    """
    from app.evidence.models import Evidence
    from app.skills.models import SkillPrerequisite, UserSkill
    from app.skills.services import STATUS_LABELS, STATUS_LEVELS

    target_role = (role or "").strip()
    demand_rows = compute_skill_demand(target_role) if target_role else []
    available_roles = get_available_roles()

    if not demand_rows:
        return {
            "role": target_role,
            "jobs_analyzed": 0,
            "role_fit": 0.0,
            "role_fit_pct": 0.0,
            "sum_demand": 0.0,
            "sum_gap": 0.0,
            "verified_skills_used": 0,
            "gaps": [],
            "learning_order": [],
            "strengths": [],
            "available_roles": available_roles,
        }

    user_skills = {
        us.skill_id: us.status
        for us in UserSkill.query.filter_by(user_id=user_id).all()
    }
    accepted_evidence_rows = Evidence.query.filter_by(
        user_id=user_id, accepted=True
    ).all()
    evidence_by_skill: dict[int, list[str]] = {}
    for ev in accepted_evidence_rows:
        evidence_by_skill.setdefault(ev.skill_id, []).append(ev.type)

    skills_by_id = {s.id: s for s in Skill.query.all()}
    prereqs_by_skill: dict[int, list[int]] = {}
    for row in SkillPrerequisite.query.all():
        prereqs_by_skill.setdefault(row.skill_id, []).append(row.prerequisite_id)

    all_items: list[dict] = []
    sum_demand = 0.0
    sum_gap = 0.0
    verified_skills_used = 0

    for drow in demand_rows:
        sid = drow["skill_id"]
        demand = float(drow["demand"])
        status = user_skills.get(sid, "unverified")
        # Verified skills only: unverified gets level 0.0.
        level = STATUS_LEVELS.get(status, 0.0)
        if status != "unverified":
            verified_skills_used += 1

        gap = round(demand * (1.0 - level), 4)
        sum_demand += demand
        sum_gap += gap

        ev_types = sorted(set(evidence_by_skill.get(sid, [])))
        ev_summary = (
            f"Accepted evidence: {', '.join(ev_types)}"
            if ev_types
            else "No accepted evidence yet"
        )
        prereq_names = [
            skills_by_id[pid].name
            for pid in prereqs_by_skill.get(sid, [])
            if pid in skills_by_id
        ]

        if status == "unverified":
            reason = (
                f"Required by {drow['demand_pct']}% of {target_role} jobs; "
                "currently Unverified (verified level 0.0)."
            )
        elif level < 1.0:
            reason = (
                f"Required by {drow['demand_pct']}% of {target_role} jobs; "
                f"currently {STATUS_LABELS[status]} (level {level})."
            )
        else:
            reason = (
                f"Required by {drow['demand_pct']}% of {target_role} jobs; "
                "Fully verified (level 1.0)."
            )

        item = {
            "skill_id": sid,
            "skill_name": drow["skill_name"],
            "domain": drow["domain"],
            "demand": round(demand, 4),
            "demand_pct": drow["demand_pct"],
            "verified_status": status,
            "verified_status_label": STATUS_LABELS.get(status, "Unverified"),
            "verified_level": level,
            "gap": gap,
            "gap_pct": round(gap * 100.0, 2),
            "reason": reason,
            "evidence": ev_summary,
            "prerequisites": prereq_names,
            "suggested_project": (
                _suggest_project_for_skill(drow["skill_name"], drow["domain"])
                if gap > 0
                else None
            ),
        }
        all_items.append(item)

    role_fit = max(0.0, min(1.0, 1.0 - (sum_gap / sum_demand))) if sum_demand > 0 else 0.0

    gaps = [item for item in all_items if item["gap"] > 0]
    gaps.sort(key=lambda item: (-item["gap"], -item["demand"], item["skill_name"]))

    learning_order = topological_order_gaps(gaps, prereqs_by_skill)
    step_by_skill = {item["skill_id"]: item["learning_step"] for item in learning_order}
    for g in gaps:
        g["learning_step"] = step_by_skill.get(g["skill_id"])

    strengths = [item for item in all_items if item["verified_level"] > 0]
    strengths.sort(key=lambda item: (-item["verified_level"], -item["demand"], item["skill_name"]))

    return {
        "role": target_role,
        "jobs_analyzed": demand_rows[0]["jobs_for_role"],
        "role_fit": round(role_fit, 4),
        "role_fit_pct": round(role_fit * 100.0, 2),
        "sum_demand": round(sum_demand, 4),
        "sum_gap": round(sum_gap, 4),
        "verified_skills_used": verified_skills_used,
        "gaps": gaps,
        "learning_order": learning_order,
        "strengths": strengths,
        "available_roles": available_roles,
    }
