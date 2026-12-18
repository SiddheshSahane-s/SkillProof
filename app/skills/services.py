"""Business logic for the skills module.

Skill ontology, prerequisites, aliases, and verification state machine.
"""

import json
from pathlib import Path

from app.evidence.models import Evidence
from app.extensions import db
from app.skills.models import Skill, SkillAlias, SkillPrerequisite, UserSkill

DEFAULT_ONTOLOGY_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "seed_ontology.json"
)

STATUS_ORDER = ("unverified", "tested", "evidence_backed", "fully_verified")

STATUS_LABELS = {
    "unverified": "Unverified",
    "tested": "Tested",
    "evidence_backed": "Evidence-backed",
    "fully_verified": "Fully verified",
}

STATUS_LEVELS = {
    "unverified": 0.0,
    "tested": 0.4,
    "evidence_backed": 0.75,
    "fully_verified": 1.0,
}

TIMELINE_REQUIREMENTS = {
    "unverified": "Skill added to profile",
    "tested": "Pass a proctored skill assessment",
    "evidence_backed": "Accepted repository/project + passed viva",
    "fully_verified": "Multiple independent accepted sources",
}


def seed_skill_ontology(ontology_path: Path | str | None = None) -> dict[str, int]:
    """Idempotently seed skills, aliases, and prerequisites from a JSON file."""
    path = Path(ontology_path) if ontology_path else DEFAULT_ONTOLOGY_PATH
    entries = json.loads(path.read_text(encoding="utf-8"))

    skills_by_name = {skill.name: skill for skill in Skill.query.all()}
    created_skills = 0

    for entry in entries:
        name = entry["name"].strip()
        domain = entry["domain"].strip()
        skill = skills_by_name.get(name)
        if skill is None:
            skill = Skill(name=name, domain=domain)
            db.session.add(skill)
            skills_by_name[name] = skill
            created_skills += 1
        elif skill.domain != domain:
            skill.domain = domain

    db.session.flush()

    existing_aliases = {
        (row.skill_id, row.alias.lower()) for row in SkillAlias.query.all()
    }
    created_aliases = 0

    for entry in entries:
        skill = skills_by_name[entry["name"].strip()]
        for raw_alias in entry.get("aliases", []):
            alias = raw_alias.strip()
            key = (skill.id, alias.lower())
            if alias and key not in existing_aliases:
                db.session.add(SkillAlias(skill_id=skill.id, alias=alias))
                existing_aliases.add(key)
                created_aliases += 1

    existing_prereqs = {
        (row.skill_id, row.prerequisite_id)
        for row in SkillPrerequisite.query.all()
    }
    created_prerequisites = 0

    for entry in entries:
        skill = skills_by_name[entry["name"].strip()]
        for prereq_name in entry.get("prerequisites", []):
            prereq = skills_by_name.get(prereq_name.strip())
            if prereq is None:
                raise ValueError(
                    f"Unknown prerequisite '{prereq_name}' for skill '{skill.name}'"
                )
            pair = (skill.id, prereq.id)
            if pair not in existing_prereqs:
                db.session.add(
                    SkillPrerequisite(skill_id=skill.id, prerequisite_id=prereq.id)
                )
                existing_prereqs.add(pair)
                created_prerequisites += 1

    db.session.commit()
    return {
        "skills_created": created_skills,
        "aliases_created": created_aliases,
        "prerequisites_created": created_prerequisites,
        "total_skills": len(skills_by_name),
    }


def get_available_skills_for_user(user_id: int) -> list[Skill]:
    """Return ontology skills not yet added to the student's profile."""
    existing_ids = {
        row.skill_id
        for row in UserSkill.query.filter_by(user_id=user_id).all()
    }
    query = Skill.query
    if existing_ids:
        query = query.filter(~Skill.id.in_(existing_ids))
    return query.order_by(Skill.domain.asc(), Skill.name.asc()).all()


def add_user_skill(user_id: int, skill_id: int) -> tuple[UserSkill | None, str | None]:
    """Add a skill to a student's profile starting strictly as 'unverified'."""
    skill = db.session.get(Skill, skill_id)
    if skill is None:
        return None, "Selected skill does not exist."

    existing = db.session.get(UserSkill, (user_id, skill_id))
    if existing is not None:
        return existing, f"{skill.name} is already in your skill profile."

    user_skill = UserSkill(user_id=user_id, skill_id=skill_id, status="unverified")
    db.session.add(user_skill)
    db.session.commit()
    return user_skill, None


def _has_accepted_assessment(accepted_evidence: list[Evidence]) -> bool:
    return any(ev.type == "assessment" and ev.accepted for ev in accepted_evidence)


def _has_accepted_repo_or_project_with_viva(
    accepted_evidence: list[Evidence], *, passed_viva: bool = False
) -> bool:
    for ev in accepted_evidence:
        if ev.accepted and ev.type in ("github", "project"):
            payload = ev.payload or {}
            if passed_viva or bool(payload.get("viva_passed")):
                return True
    return False


def _has_multiple_independent_sources(accepted_evidence: list[Evidence]) -> bool:
    """Require >= 2 distinct independent accepted proof sources beyond assessment."""
    independent_sources: set[tuple[str, str]] = set()
    for ev in accepted_evidence:
        if not ev.accepted or ev.type not in ("github", "project", "certificate"):
            continue
        payload = ev.payload or {}
        source_ref = str(
            payload.get("repo_url")
            or payload.get("source_ref")
            or payload.get("certificate_id")
            or payload.get("project_url")
            or ev.id
        )
        independent_sources.add((ev.type, source_ref))
    return len(independent_sources) >= 2


def evaluate_next_status(
    current_status: str,
    accepted_evidence: list[Evidence],
    *,
    passed_viva: bool = False,
) -> str:
    """Compute the next verification state along Unverified -> Tested -> Evidence-backed -> Fully verified.

    Only accepted evidence (accepted=True) can trigger transitions. Status never
    regresses and never skips intermediate verification stages.
    """
    if current_status not in STATUS_ORDER:
        raise ValueError(f"Unsupported skill status: {current_status}")

    accepted_only = [ev for ev in accepted_evidence if ev.accepted]
    status = current_status

    if status == "unverified" and _has_accepted_assessment(accepted_only):
        status = "tested"

    if status == "tested" and _has_accepted_repo_or_project_with_viva(
        accepted_only, passed_viva=passed_viva
    ):
        status = "evidence_backed"

    if status == "evidence_backed" and _has_multiple_independent_sources(
        accepted_only
    ):
        status = "fully_verified"

    return status


def transition_skill_status(
    user_id: int,
    skill_id: int,
    *,
    trigger_evidence: Evidence | None = None,
    passed_viva: bool = False,
) -> dict:
    """Attempt a state transition for a user's skill using accepted evidence only."""
    user_skill = db.session.get(UserSkill, (user_id, skill_id))
    if user_skill is None:
        user_skill = UserSkill(user_id=user_id, skill_id=skill_id, status="unverified")
        db.session.add(user_skill)
        db.session.flush()

    previous_status = user_skill.status

    if trigger_evidence is not None and not trigger_evidence.accepted:
        return {
            "changed": False,
            "previous_status": previous_status,
            "new_status": previous_status,
            "reason": "Evidence not accepted; status unchanged (retry or viva allowed).",
        }

    accepted_evidence = (
        Evidence.query.filter_by(user_id=user_id, skill_id=skill_id, accepted=True)
        .order_by(Evidence.created_at.asc(), Evidence.id.asc())
        .all()
    )
    new_status = evaluate_next_status(
        previous_status, accepted_evidence, passed_viva=passed_viva
    )

    changed = new_status != previous_status
    if changed:
        user_skill.status = new_status
        db.session.commit()

    return {
        "changed": changed,
        "previous_status": previous_status,
        "new_status": new_status,
        "reason": (
            f"Transitioned from {STATUS_LABELS[previous_status]} to {STATUS_LABELS[new_status]}."
            if changed
            else "Transition requirements not yet met; status unchanged."
        ),
    }


def _build_timeline(current_status: str) -> list[dict]:
    current_idx = STATUS_ORDER.index(current_status)
    steps = []
    for idx, status_key in enumerate(STATUS_ORDER):
        if idx < current_idx:
            state = "completed"
        elif idx == current_idx:
            state = "current"
        else:
            state = "upcoming"
        steps.append(
            {
                "key": status_key,
                "label": STATUS_LABELS[status_key],
                "requirement": TIMELINE_REQUIREMENTS[status_key],
                "state": state,
            }
        )
    return steps


def get_student_skills_with_timeline(user_id: int) -> list[dict]:
    """Return all student skills with status timeline, prerequisites, and evidence."""
    user_skills = (
        db.session.query(UserSkill, Skill)
        .join(Skill, Skill.id == UserSkill.skill_id)
        .filter(UserSkill.user_id == user_id)
        .order_by(UserSkill.updated_at.desc(), Skill.name.asc())
        .all()
    )

    user_status_by_skill = {us.skill_id: us.status for us, _ in user_skills}
    all_skills_by_id = {s.id: s for s in Skill.query.all()}
    prereq_rows = SkillPrerequisite.query.all()
    prereqs_by_skill: dict[int, list[int]] = {}
    for row in prereq_rows:
        prereqs_by_skill.setdefault(row.skill_id, []).append(row.prerequisite_id)

    evidence_rows = (
        Evidence.query.filter_by(user_id=user_id)
        .order_by(Evidence.created_at.desc(), Evidence.id.desc())
        .all()
    )
    evidence_by_skill: dict[int, list[dict]] = {}
    for ev in evidence_rows:
        evidence_by_skill.setdefault(ev.skill_id, []).append(
            {
                "id": ev.id,
                "type": ev.type,
                "accepted": ev.accepted,
                "created_at": ev.created_at,
                "status_note": (
                    "Accepted"
                    if ev.accepted
                    else "Not accepted — status unchanged (retry allowed)"
                ),
            }
        )

    items = []
    for us, skill in user_skills:
        prereqs = []
        for prereq_id in prereqs_by_skill.get(skill.id, []):
            prereq_skill = all_skills_by_id.get(prereq_id)
            if prereq_skill is None:
                continue
            prereq_status = user_status_by_skill.get(prereq_id, "unverified")
            prereqs.append(
                {
                    "id": prereq_id,
                    "name": prereq_skill.name,
                    "met": prereq_status != "unverified",
                    "status_label": STATUS_LABELS.get(prereq_status, "Unverified"),
                }
            )

        items.append(
            {
                "skill_id": skill.id,
                "skill_name": skill.name,
                "domain": skill.domain,
                "status": us.status,
                "status_label": STATUS_LABELS[us.status],
                "updated_at": us.updated_at,
                "timeline": _build_timeline(us.status),
                "prerequisites": prereqs,
                "evidence_items": evidence_by_skill.get(skill.id, []),
            }
        )
    return items


def get_student_dashboard_summary(user_id: int) -> dict:
    """Aggregate student skill counts and verified skills for /student/dashboard."""
    items = get_student_skills_with_timeline(user_id)
    counts = {status: 0 for status in STATUS_ORDER}
    for item in items:
        counts[item["status"]] += 1

    verified_skills = [
        item for item in items if item["status"] != "unverified"
    ]
    return {
        "total_skills": len(items),
        "verified_count": len(verified_skills),
        "counts": counts,
        "verified_skills": verified_skills,
        "all_skills": items,
    }


POINT_INCREASE_GUIDE = [
    {
        "method": "Skill Assessment",
        "key": "assessment",
        "base": 100,
        "max_single": 200,
        "cap": 300,
        "stage_unlock": "Unverified -> Tested",
        "summary": "+100 to +200 pts on passing timed MCQ + coding test (70%+).",
    },
    {
        "method": "GitHub Repository",
        "key": "github",
        "base": 150,
        "max_single": 300,
        "cap": 450,
        "stage_unlock": "Tested -> Evidence-backed",
        "summary": "+150 to +300 pts after AI codebase review & clearing viva (70/100+).",
    },
    {
        "method": "Manual Project",
        "key": "project",
        "base": 120,
        "max_single": 240,
        "cap": 360,
        "stage_unlock": "Tested -> Evidence-backed",
        "summary": "+120 to +240 pts after project analysis & clearing viva (70/100+).",
    },
    {
        "method": "Certificate",
        "key": "certificate",
        "base": 80,
        "max_single": 160,
        "cap": 240,
        "stage_unlock": "Evidence-backed -> Fully verified",
        "summary": "+80 to +160 pts after certificate verification & clearing viva (70/100+).",
    },
]


def get_student_dashboard_charts(skill_summary: dict, points_summary: dict) -> dict:
    """Build Chart.js payloads for the student dashboard."""
    counts = skill_summary.get("counts", {})
    by_cat = points_summary.get("by_category", {})
    by_skill = points_summary.get("by_skill", {})
    all_skills = skill_summary.get("all_skills", [])

    skill_labels = [item["skill_name"] for item in all_skills[:8]]
    skill_levels = [
        round(STATUS_LEVELS.get(item["status"], 0.0) * 100.0, 1)
        for item in all_skills[:8]
    ]
    skill_points = [
        round(float(by_skill.get(item["skill_id"], 0.0)), 1)
        for item in all_skills[:8]
    ]

    return {
        "status_distribution": {
            "labels": ["Unverified", "Tested", "Evidence-backed", "Fully verified"],
            "values": [
                counts.get("unverified", 0),
                counts.get("tested", 0),
                counts.get("evidence_backed", 0),
                counts.get("fully_verified", 0),
            ],
        },
        "points_by_category": {
            "labels": ["Assessment", "GitHub Repo", "Project", "Certificate"],
            "values": [
                by_cat.get("assessment", 0.0),
                by_cat.get("github", 0.0),
                by_cat.get("project", 0.0),
                by_cat.get("certificate", 0.0),
            ],
        },
        "skill_progress": {
            "labels": skill_labels,
            "levels": skill_levels,
            "points": skill_points,
        },
    }
