"""Business logic for the analytics module.

Golden Rule 5: College dashboard shows aggregates only for linked students and
hides all metrics below the college's minimum group size.
"""

from sqlalchemy import func

from app.auth.models import College, StudentProfile, User
from app.extensions import db
from app.gap_engine.services import compute_role_gap_report, get_available_roles
from app.scoring.services import get_user_points_summary
from app.skills.models import Skill, UserSkill
from app.skills.services import STATUS_ORDER


def list_colleges() -> list[College]:
    """List colleges ordered by joined status then name."""
    return College.query.order_by(College.joined.desc(), College.name.asc()).all()


def get_college_profile_data(user: User) -> dict:
    """Return profile metadata for the college assigned to this college_admin user."""
    college = db.session.get(College, user.college_id) if user.college_id else None
    if college is None:
        return {
            "linked": False,
            "college_id": None,
            "name": "",
            "joined": False,
            "min_group_size": 5,
            "linked_students": 0,
            "admin_email": user.email,
        }
    linked_students = StudentProfile.query.filter_by(college_id=college.id).count()
    return {
        "linked": True,
        "college_id": college.id,
        "name": college.name,
        "joined": bool(college.joined),
        "min_group_size": int(college.min_group_size or 5),
        "linked_students": linked_students,
        "admin_email": user.email,
    }


def update_college_profile(
    user: User,
    *,
    college_name: str,
    min_group_size: int = 5,
) -> tuple[College | None, str | None]:
    """Update the college_admin's own college profile (never switch across other colleges)."""
    clean_name = (college_name or "").strip()
    if len(clean_name) < 2:
        return None, "College name must be at least 2 characters."
    if min_group_size < 1 or min_group_size > 1000:
        return None, "Minimum cohort group size must be between 1 and 1000."

    if user.college_id is not None:
        college = db.session.get(College, user.college_id)
        if college is None:
            return None, "Assigned college record was not found."
        duplicate = College.query.filter(
            func.lower(College.name) == clean_name.lower(),
            College.id != college.id,
        ).first()
        if duplicate is not None:
            return None, "Another college already uses that name."
        college.name = clean_name[:255]
        college.joined = True
        college.min_group_size = int(min_group_size)
        db.session.commit()
        return college, None

    # Unlinked admin can claim or create a college once (only if no other admin owns it)
    college = College.query.filter(func.lower(College.name) == clean_name.lower()).first()
    if college is not None:
        other_admin = User.query.filter(
            User.role == "college_admin",
            User.college_id == college.id,
            User.id != user.id,
        ).first()
        if other_admin is not None:
            return None, "This college already has a registered College Admin profile."
        college.joined = True
        college.min_group_size = int(min_group_size)
    else:
        college = College(
            name=clean_name[:255],
            joined=True,
            min_group_size=int(min_group_size),
        )
        db.session.add(college)
        db.session.flush()

    user.college_id = college.id
    db.session.commit()
    return college, None


def get_college_aggregate_analytics(
    college_id: int | None = None,
    *,
    allow_fallback_first: bool = True,
) -> dict:
    """Compute aggregate-only analytics for linked students of a college.

    Never exposes individual student rows or PII, and hides metrics whenever
    the linked cohort size is below college.min_group_size.
    """
    if college_id is not None:
        college = db.session.get(College, college_id)
    elif allow_fallback_first:
        college = (
            College.query.order_by(College.joined.desc(), College.id.asc()).first()
        )
    else:
        college = None

    if college is None:
        return {
            "visible": False,
            "college": None,
            "linked_students": 0,
            "min_group_size": 5,
            "reason": "No college profile is linked to this admin account yet. Set up your College Profile first.",
            "kpis": None,
            "charts": None,
        }

    linked_profiles = StudentProfile.query.filter_by(college_id=college.id).all()
    linked_count = len(linked_profiles)
    min_size = int(college.min_group_size or 5)

    college_info = {
        "id": college.id,
        "name": college.name,
        "joined": bool(college.joined),
        "min_group_size": min_size,
    }

    if linked_count < min_size:
        return {
            "visible": False,
            "college": college_info,
            "linked_students": linked_count,
            "min_group_size": min_size,
            "reason": (
                f"Aggregate analytics hidden below minimum group size "
                f"({linked_count}/{min_size} linked students)."
            ),
            "kpis": None,
            "charts": None,
        }

    student_ids = [p.user_id for p in linked_profiles]
    skill_rows = (
        db.session.query(UserSkill, Skill)
        .join(Skill, Skill.id == UserSkill.skill_id)
        .filter(UserSkill.user_id.in_(student_ids))
        .all()
    )

    status_counts = {status: 0 for status in STATUS_ORDER}
    verified_students_per_skill: dict[str, set[int]] = {}
    total_verified_entries = 0

    for us, skill in skill_rows:
        status_counts[us.status] = status_counts.get(us.status, 0) + 1
        if us.status != "unverified":
            total_verified_entries += 1
            verified_students_per_skill.setdefault(skill.name, set()).add(us.user_id)

    top_skills = sorted(
        (
            {"skill_name": name, "verified_students": len(uids)}
            for name, uids in verified_students_per_skill.items()
        ),
        key=lambda item: (-item["verified_students"], item["skill_name"]),
    )[:8]

    total_points = sum(
        get_user_points_summary(uid)["verified_points"] for uid in student_ids
    )
    avg_points = round(total_points / linked_count, 2)
    avg_verified_skills = round(total_verified_entries / linked_count, 2)

    roles = get_available_roles()[:6]
    role_fit_averages = []
    for role in roles:
        fits = [
            compute_role_gap_report(uid, role)["role_fit_pct"]
            for uid in student_ids
        ]
        avg_fit = round(sum(fits) / len(fits), 2) if fits else 0.0
        role_fit_averages.append({"role": role, "avg_role_fit_pct": avg_fit})

    return {
        "visible": True,
        "college": college_info,
        "linked_students": linked_count,
        "min_group_size": min_size,
        "reason": None,
        "kpis": {
            "linked_students": linked_count,
            "total_verified_skills": total_verified_entries,
            "avg_verified_skills": avg_verified_skills,
            "avg_verified_points": avg_points,
        },
        "charts": {
            "status_distribution": {
                "labels": ["Unverified", "Tested", "Evidence-backed", "Fully verified"],
                "values": [
                    status_counts["unverified"],
                    status_counts["tested"],
                    status_counts["evidence_backed"],
                    status_counts["fully_verified"],
                ],
            },
            "top_verified_skills": {
                "labels": [item["skill_name"] for item in top_skills],
                "values": [item["verified_students"] for item in top_skills],
            },
            "role_fit_averages": {
                "labels": [item["role"] for item in role_fit_averages],
                "values": [item["avg_role_fit_pct"] for item in role_fit_averages],
            },
        },
    }
