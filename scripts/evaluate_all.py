"""Comprehensive Step 13 evaluation suite for SkillProof.

Computes deterministic metrics matching technical_architecture.md Section 13:
1. Skill extraction accuracy (precision/recall/F1 on 60 hand-labelled JDs)
2. Skill ontology matching accuracy (alias + embedding benchmark)
3. Integrity flag precision/recall (genuine vs copied vs AI-style repos)
4. Role-fit improvement (before vs after completing recommended project)
5. Recruiter ranking agreement with human picks (top-1 and pairwise agreement)
"""

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import create_app  # noqa: E402
from app.auth.services import register_user  # noqa: E402
from app.config import TestingConfig  # noqa: E402
from app.evidence.models import Evidence  # noqa: E402
from app.evidence.services import submit_project_evidence  # noqa: E402
from app.extensions import db  # noqa: E402
from app.gap_engine.services import (  # noqa: E402
    compute_role_gap_report,
    ensure_skill_embeddings,
    evaluate_extraction_pipeline,
    map_term_to_skill,
    run_jd_pipeline,
)
from app.integrity.services import REFERENCE_SNIPPETS, run_integrity_pipeline  # noqa: E402
from app.recruiter.services import rank_candidates_for_requirement  # noqa: E402
from app.skills.models import Skill, UserSkill  # noqa: E402
from app.skills.services import seed_skill_ontology, transition_skill_status  # noqa: E402

MATCHING_BENCHMARK = [
    ("python3", "Python"),
    ("py", "Python"),
    ("postgres", "PostgreSQL"),
    ("pgvector", "PostgreSQL"),
    ("k8s", "Kubernetes"),
    ("sklearn", "Scikit-learn"),
    ("reactjs", "React"),
    ("nodejs", "Node.js"),
    ("github actions", "CI/CD"),
    ("pytest", "Unit Testing"),
    ("ts", "TypeScript"),
    ("nlp", "Natural Language Processing"),
    ("sql queries", "SQL"),
    ("pandas dataframes", "Pandas"),
    ("docker containers", "Docker"),
    ("flask web apps", "Flask"),
]


def evaluate_matching_accuracy() -> dict:
    """Measure ontology mapping accuracy across alias and embedding surface forms."""
    ensure_skill_embeddings()
    correct = 0
    details = []
    for term, expected_name in MATCHING_BENCHMARK:
        mapped = map_term_to_skill(term)
        predicted = mapped["skill_name"] if mapped else None
        ok = predicted == expected_name
        if ok:
            correct += 1
        details.append({"term": term, "expected": expected_name, "predicted": predicted, "ok": ok})

    total = len(MATCHING_BENCHMARK)
    return {
        "total_terms": total,
        "correct": correct,
        "accuracy": round(correct / total, 4) if total else 0.0,
    }


def evaluate_integrity_flags(python_skill_id: int) -> dict:
    """Measure integrity flag precision/recall on genuine, copied, and AI-made repos."""
    # Create 2 evaluation users
    u_genuine, _ = register_user(
        email="eval_genuine@example.com",
        password="EvalPassword123",
        role="student",
        student_type="independent",
    )
    u_suspect, _ = register_user(
        email="eval_suspect@example.com",
        password="EvalPassword123",
        role="student",
        student_type="independent",
    )

    genuine_samples = [
        {
            "repo.py": (
                "def moving_average(values, window):\n"
                "    if window <= 0:\n"
                "        raise ValueError('window must be positive')\n"
                "    out = []\n"
                "    for idx in range(len(values) - window + 1):\n"
                "        chunk = values[idx : idx + window]\n"
                "        out.append(sum(chunk) / window)\n"
                "    return out\n"
            )
        },
        {
            "parser.py": (
                "class TokenScanner:\n"
                "    def __init__(self, source):\n"
                "        self.source = source\n\n"
                "    def scan_words(self):\n"
                "        words = []\n"
                "        for raw in self.source.split():\n"
                "            cleaned = raw.strip(',.!?:;')\n"
                "            if cleaned:\n"
                "                words.append(cleaned.lower())\n"
                "        return words\n"
            )
        },
        {
            "metrics.py": (
                "def precision_recall(tp, fp, fn):\n"
                "    p = tp / (tp + fp) if (tp + fp) else 0.0\n"
                "    r = tp / (tp + fn) if (tp + fn) else 0.0\n"
                "    return round(p, 4), round(r, 4)\n"
            )
        },
    ]

    copied_samples = [
        {"app.py": REFERENCE_SNIPPETS["tutorial_flask_crud"]},
        {"solve.py": REFERENCE_SNIPPETS["tutorial_positive_count"]},
        {"bs.py": REFERENCE_SNIPPETS["tutorial_binary_search"]},
    ]

    ai_samples = [
        {
            "helper.py": "\n".join(
                [
                    "# Here is a clean helper function to process items",
                    "# Sure, let's initialize the configuration parameters",
                    "# Below is an example of clean data processing",
                    "# Importantly, this function initializes state cleanly",
                    "def run_helper(items):",
                    "    # Helper function to normalize input records",
                    "    result = [str(i).strip() for i in items if i]",
                    "    # In summary, return the normalized list",
                    "    return result",
                ]
            )
        },
        {
            "service.py": "\n".join(
                [
                    "# Certainly, here is the requested implementation",
                    "# This function initializes the service pipeline",
                    "# As requested, below is an example workflow",
                    "# Importantly, validate every record before returning",
                    "def transform_payload(rows):",
                    "    # Helper function to format payload dictionaries",
                    "    formatted = [{'id': r} for r in rows if r is not None]",
                    "    # In summary, return all formatted payload dictionaries",
                    "    return formatted",
                ]
            )
        },
    ]

    # Ground truth: (user_id, files, should_flag)
    cases = (
        [(u_genuine.id, files, False) for files in genuine_samples]
        + [(u_suspect.id, files, True) for files in copied_samples]
        + [(u_suspect.id, files, True) for files in ai_samples]
    )

    tp = fp = fn = tn = 0
    for idx, (uid, files, expected_flag) in enumerate(cases, start=1):
        ev = Evidence(
            user_id=uid,
            skill_id=python_skill_id,
            type="github",
            payload={"repo_full_name": f"eval/repo-{idx}", "files": files},
            accepted=False,
        )
        db.session.add(ev)
        db.session.commit()

        res = run_integrity_pipeline(ev.id)
        predicted_flag = bool(res["flagged"])
        if expected_flag and predicted_flag:
            tp += 1
        elif not expected_flag and predicted_flag:
            fp += 1
        elif expected_flag and not predicted_flag:
            fn += 1
        else:
            tn += 1

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    return {
        "total_repos": len(cases),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "flag_precision": round(precision, 4),
        "flag_recall": round(recall, 4),
    }


def evaluate_role_fit_improvement() -> dict:
    """Measure role-fit before vs after completing the top recommended gap project."""
    student, _ = register_user(
        email="eval_growth@example.com",
        password="EvalPassword123",
        role="student",
        student_type="independent",
    )
    sql_skill = Skill.query.filter_by(name="SQL").one()
    db.session.add(
        UserSkill(user_id=student.id, skill_id=sql_skill.id, status="tested")
    )
    db.session.commit()

    before = compute_role_gap_report(student.id, "Data Analyst")
    top_gap = before["gaps"][0]
    project = top_gap["suggested_project"]

    # Ensure skill starts at least tested so project + viva moves it to evidence_backed
    if top_gap["verified_status"] == "unverified":
        db.session.add(
            UserSkill(
                user_id=student.id,
                skill_id=top_gap["skill_id"],
                status="tested",
            )
        )
        db.session.commit()

    submit_project_evidence(
        student.id,
        top_gap["skill_id"],
        title=project["title"],
        description=f"{project['summary']} Built with {top_gap['skill_name']}.",
        project_url="https://github.com/eval/recommended-project",
        viva_passed=True,
    )
    transition_skill_status(student.id, top_gap["skill_id"], passed_viva=True)

    after = compute_role_gap_report(student.id, "Data Analyst")
    return {
        "role": "Data Analyst",
        "target_skill": top_gap["skill_name"],
        "role_fit_before_pct": before["role_fit_pct"],
        "role_fit_after_pct": after["role_fit_pct"],
        "improvement_pct": round(after["role_fit_pct"] - before["role_fit_pct"], 2),
    }


def evaluate_recruiter_ranking_agreement() -> dict:
    """Compare verified-only recruiter ranking against human expert picks."""
    python_s = Skill.query.filter_by(name="Python").one()
    sql_s = Skill.query.filter_by(name="SQL").one()
    flask_s = Skill.query.filter_by(name="Flask").one()

    # Clear prior students' skills only inside this fresh TestingConfig session by using dedicated users
    c_top, _ = register_user(
        email="rank_top@example.com", password="EvalPassword123", role="student"
    )
    c_mid, _ = register_user(
        email="rank_mid@example.com", password="EvalPassword123", role="student"
    )
    c_low, _ = register_user(
        email="rank_low@example.com", password="EvalPassword123", role="student"
    )

    db.session.add_all(
        [
            # Human pick #1: all 3 skills fully verified
            UserSkill(user_id=c_top.id, skill_id=python_s.id, status="fully_verified"),
            UserSkill(user_id=c_top.id, skill_id=sql_s.id, status="fully_verified"),
            UserSkill(user_id=c_top.id, skill_id=flask_s.id, status="fully_verified"),
            # Human pick #2: Python + SQL tested
            UserSkill(user_id=c_mid.id, skill_id=python_s.id, status="tested"),
            UserSkill(user_id=c_mid.id, skill_id=sql_s.id, status="tested"),
            # Human pick #3: Python tested only
            UserSkill(user_id=c_low.id, skill_id=python_s.id, status="tested"),
        ]
    )
    db.session.commit()

    ranked = rank_candidates_for_requirement(
        "Backend engineer skilled in Python, SQL, and Flask"
    )["candidates"]
    relevant_order = [
        c["student_id"]
        for c in ranked
        if c["student_id"] in (c_top.id, c_mid.id, c_low.id)
    ]
    human_order = [c_top.id, c_mid.id, c_low.id]

    pairs = [(0, 1), (0, 2), (1, 2)]
    pos = {sid: idx for idx, sid in enumerate(relevant_order)}
    agreed_pairs = sum(
        1 for i, j in pairs if pos.get(human_order[i], 99) < pos.get(human_order[j], 99)
    )
    return {
        "top_1_matches_human_pick": bool(relevant_order and relevant_order[0] == human_order[0]),
        "pairwise_agreement": round(agreed_pairs / len(pairs), 4),
    }


def run_all_evaluations() -> dict:
    """Run all 5 evaluation benchmarks inside an isolated TestingConfig app."""
    app = create_app(TestingConfig)
    with app.app_context():
        db.create_all()
        seed_skill_ontology()
        run_jd_pipeline(use_llm=False)

        python_skill = Skill.query.filter_by(name="Python").one()

        extraction = evaluate_extraction_pipeline(use_llm=False)
        matching = evaluate_matching_accuracy()
        integrity = evaluate_integrity_flags(python_skill.id)
        role_fit_growth = evaluate_role_fit_improvement()
        recruiter_agreement = evaluate_recruiter_ranking_agreement()

        db.session.remove()
        db.drop_all()

    return {
        "skill_extraction": extraction,
        "ontology_matching": matching,
        "integrity_flags": integrity,
        "role_fit_improvement": role_fit_growth,
        "recruiter_ranking_agreement": recruiter_agreement,
    }


if __name__ == "__main__":
    report = run_all_evaluations()
    print(json.dumps(report, indent=2))
