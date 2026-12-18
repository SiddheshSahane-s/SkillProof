"""Idempotent synthetic cohort and sample college seeding for SkillProof demos."""

import json
from pathlib import Path

from app.auth.models import College, StudentProfile, User
from app.auth.services import register_user
from app.evidence.models import Evidence
from app.extensions import db
from app.gap_engine.models import Job
from app.gap_engine.services import run_jd_pipeline
from app.integrity.services import REFERENCE_SNIPPETS, run_integrity_pipeline
from app.leaderboard.services import rebuild_leaderboards
from app.locations import DEFAULT_DISTRICT, DEFAULT_STATE, PUNE_AREAS
from app.scoring.services import award_points_for_evidence
from app.skills.models import Skill, UserSkill
from app.skills.services import seed_skill_ontology, transition_skill_status

DEFAULT_SYNTHETIC_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "synthetic_students.json"
)

_AI_STYLE_SAMPLE = "\n".join(
    [
        "# Here is a clean helper function to compute normalized metrics",
        "# Sure, let's initialize the configuration values reliably",
        "# Below is an example of structured processing",
        "# Importantly, this function initializes state cleanly",
        "def process_synthetic_records(records):",
        "    # Helper function to clean whitespace values",
        "    cleaned = [str(r).strip() for r in records if r]",
        "    # In summary, return the cleaned records list",
        "    return cleaned",
    ]
)


def seed_synthetic_data(dataset_path: Path | str | None = None) -> dict:
    """Idempotently populate ontology, JDs, sample college, and 50-100 synthetic students."""
    if Skill.query.count() == 0:
        seed_skill_ontology()
    if Job.query.count() == 0:
        run_jd_pipeline(use_llm=False)

    path = Path(dataset_path) if dataset_path else DEFAULT_SYNTHETIC_PATH
    data = json.loads(path.read_text(encoding="utf-8"))

    college_cfg = data["sample_college"]
    college = College.query.filter_by(name=college_cfg["name"]).first()
    if college is None:
        college = College(
            name=college_cfg["name"],
            joined=bool(college_cfg["joined"]),
            min_group_size=int(college_cfg["min_group_size"]),
        )
        db.session.add(college)
        db.session.commit()
    else:
        college.joined = bool(college_cfg["joined"])
        college.min_group_size = int(college_cfg["min_group_size"])
        db.session.commit()

    demo_accounts = data["demo_accounts"]
    default_pw = demo_accounts["default_password"]

    for role, email in (
        ("recruiter", demo_accounts["recruiter_email"]),
        ("college_admin", demo_accounts["college_admin_email"]),
    ):
        existing = User.query.filter_by(email=email).first()
        if existing is None:
            register_user(
                email=email,
                password=default_pw,
                role=role,
                college_name=college.name if role == "college_admin" else None,
            )
        elif role == "college_admin" and existing.college_id is None:
            existing.college_id = college.id
            db.session.commit()

    skills_by_name = {s.name: s for s in Skill.query.all()}

    students_created = 0
    flagged_repos = 0

    for idx, spec in enumerate(data["students"], start=1):
        existing_user = User.query.filter_by(email=spec["email"]).first()
        if existing_user is not None:
            continue

        area_name = spec.get("area") or PUNE_AREAS[(idx - 1) % len(PUNE_AREAS)]
        full_name = spec.get("full_name") or (
            spec.get("username") or spec["email"].split("@", 1)[0]
        ).replace("_", " ").title()

        user, err = register_user(
            email=spec["email"],
            password=default_pw,
            role="student",
            student_type=spec["account_type"],
            college_name=spec["college_name"],
            city_or_state=f"{area_name}, {DEFAULT_DISTRICT}, {DEFAULT_STATE}",
            username=spec.get("username"),
            full_name=full_name,
            state=DEFAULT_STATE,
            district=DEFAULT_DISTRICT,
            area=area_name,
        )
        if err or user is None:
            continue

        students_created += 1
        profile = db.session.get(StudentProfile, user.id)
        if profile is not None:
            profile.leaderboard_opt_in = bool(spec.get("leaderboard_opt_in", False))
            if spec["account_type"] == "college" and college.joined:
                profile.location_source = "verified"

        kind = spec["profile_kind"]
        for sk_spec in spec.get("skills", []):
            skill = skills_by_name.get(sk_spec["name"])
            if skill is None:
                continue
            difficulty = sk_spec.get("difficulty", "medium")

            db.session.add(
                UserSkill(user_id=user.id, skill_id=skill.id, status="unverified")
            )
            db.session.flush()

            ev_assess = Evidence(
                user_id=user.id,
                skill_id=skill.id,
                type="assessment",
                payload={"score": 88, "synthetic": True},
                accepted=True,
            )
            db.session.add(ev_assess)
            db.session.commit()
            transition_skill_status(user.id, skill.id, trigger_evidence=ev_assess)
            award_points_for_evidence(ev_assess.id, difficulty=difficulty, age_in_days=5.0)

            target_status = sk_spec.get("status", "tested")
            if kind == "genuine" and target_status in ("evidence_backed", "fully_verified"):
                unique_code = (
                    f"def solve_task_{user.id}_{skill.id}(items):\n"
                    f"    total = 0\n"
                    f"    for val in items:\n"
                    f"        if val > {idx % 5}:\n"
                    f"            total += val\n"
                    f"    return total\n"
                )
                ev_repo = Evidence(
                    user_id=user.id,
                    skill_id=skill.id,
                    type="github",
                    payload={
                        "repo_full_name": f"student{user.id}/{skill.name.lower().replace(' ', '-')}-lab",
                        "files": {"main.py": unique_code},
                        "viva_passed": True,
                    },
                    accepted=True,
                )
                db.session.add(ev_repo)
                db.session.commit()
                transition_skill_status(
                    user.id, skill.id, trigger_evidence=ev_repo, passed_viva=True
                )
                award_points_for_evidence(ev_repo.id, difficulty=difficulty, age_in_days=3.0)

                if target_status == "fully_verified":
                    ev_cert = Evidence(
                        user_id=user.id,
                        skill_id=skill.id,
                        type="certificate",
                        payload={"certificate_id": f"SYNTH-CERT-{user.id}-{skill.id}"},
                        accepted=True,
                    )
                    db.session.add(ev_cert)
                    db.session.commit()
                    transition_skill_status(
                        user.id, skill.id, trigger_evidence=ev_cert
                    )
                    award_points_for_evidence(ev_cert.id, difficulty=difficulty, age_in_days=2.0)

            elif kind == "copied":
                ev_copied = Evidence(
                    user_id=user.id,
                    skill_id=skill.id,
                    type="github",
                    payload={
                        "repo_full_name": f"copied{user.id}/tutorial-flask-crud",
                        "files": {"app.py": REFERENCE_SNIPPETS["tutorial_flask_crud"]},
                    },
                    accepted=False,
                )
                db.session.add(ev_copied)
                db.session.commit()
                run_integrity_pipeline(ev_copied.id)
                flagged_repos += 1

            elif kind == "ai_made":
                ev_ai = Evidence(
                    user_id=user.id,
                    skill_id=skill.id,
                    type="github",
                    payload={
                        "repo_full_name": f"ai{user.id}/generated-helper",
                        "files": {"helper.py": _AI_STYLE_SAMPLE},
                    },
                    accepted=False,
                )
                db.session.add(ev_ai)
                db.session.commit()
                run_integrity_pipeline(ev_ai.id)
                flagged_repos += 1

    rebuild_leaderboards()

    # Seed a few simulated recruiter contact requests so recruiter dashboard feels alive
    from app.recruiter.models import ContactRequest

    recruiter_user = User.query.filter_by(email=demo_accounts["recruiter_email"]).first()
    if recruiter_user is not None and ContactRequest.query.filter_by(recruiter_id=recruiter_user.id).count() == 0:
        sim_students = (
            User.query.filter(
                User.role == "student",
                User.email.like("%@xyzcollege.edu"),
            )
            .order_by(User.id.asc())
            .limit(4)
            .all()
        )
        for idx_req, st in enumerate(sim_students):
            db.session.add(
                ContactRequest(
                    recruiter_id=recruiter_user.id,
                    student_id=st.id,
                    status="accepted" if idx_req == 0 else "pending",
                )
            )
        db.session.commit()

    total_students = User.query.filter_by(role="student").count()
    return {
        "students_created": students_created,
        "total_students": total_students,
        "flagged_repos_created": flagged_repos,
        "college_name": college.name,
        "college_id": college.id,
    }
