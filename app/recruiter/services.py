"""Business logic for the recruiter module.

Reuses Step 4 JD skill extraction + mapping, ranks students strictly by
verified skills without name, gender, or college input, and gates student
contact details behind explicit ContactRequest acceptance.
"""

from app.auth.models import StudentProfile, User
from app.evidence.models import Evidence
from app.extensions import db
from app.recruiter.models import CONTACT_REQUEST_STATUSES, ContactRequest
from app.skills.models import Skill, UserSkill
from app.skills.services import STATUS_LABELS, STATUS_LEVELS


def parse_requirement_to_skills(
    requirement_text: str,
    *,
    use_llm: bool = False,
) -> list[dict]:
    """Extract and map a recruiter's job requirement text to ontology skills."""
    cleaned = (requirement_text or "").strip()
    if not cleaned:
        return []

    from app.gap_engine.services import extract_skills_from_jd, map_term_to_skill

    terms = extract_skills_from_jd(cleaned, use_llm=use_llm)
    by_skill: dict[int, dict] = {}
    for term in terms:
        mapped = map_term_to_skill(term)
        if mapped is None:
            continue
        sid = mapped["skill_id"]
        prev = by_skill.get(sid)
        if prev is None or mapped["confidence"] > prev["confidence"]:
            by_skill[sid] = mapped

    return sorted(
        by_skill.values(),
        key=lambda item: (-item["confidence"], item["skill_name"]),
    )


def rank_candidates_for_requirement(
    requirement_text: str,
    *,
    recruiter_id: int | None = None,
    use_llm: bool = False,
    limit: int = 25,
) -> dict:
    """Rank students by verified skills only; never use name, gender, or college."""
    parsed_skills = parse_requirement_to_skills(requirement_text, use_llm=use_llm)
    if not parsed_skills:
        return {
            "parsed_skills": [],
            "candidates": [],
            "total_matches": 0,
        }

    total_weight = sum(float(s["confidence"]) for s in parsed_skills) or 1.0
    required_ids = [s["skill_id"] for s in parsed_skills]

    students = User.query.filter_by(role="student").order_by(User.id.asc()).all()
    if not students:
        return {
            "parsed_skills": parsed_skills,
            "candidates": [],
            "total_matches": 0,
        }

    verified_rows = UserSkill.query.filter(
        UserSkill.skill_id.in_(required_ids),
        UserSkill.status != "unverified",
    ).all()
    status_by_user_skill: dict[tuple[int, int], str] = {
        (row.user_id, row.skill_id): row.status for row in verified_rows
    }

    accepted_ev_rows = Evidence.query.filter(
        Evidence.skill_id.in_(required_ids),
        Evidence.accepted.is_(True),
    ).all()
    ev_types_by_user_skill: dict[tuple[int, int], set[str]] = {}
    for ev in accepted_ev_rows:
        ev_types_by_user_skill.setdefault((ev.user_id, ev.skill_id), set()).add(ev.type)

    contact_by_student: dict[int, ContactRequest] = {}
    if recruiter_id is not None:
        for req in ContactRequest.query.filter_by(recruiter_id=recruiter_id).all():
            contact_by_student[req.student_id] = req

    profiles_by_id = {p.user_id: p for p in StudentProfile.query.all()}

    candidates = []
    for student in students:
        weighted_sum = 0.0
        matched_count = 0
        reasons = []
        missing_skills = []

        for req_skill in parsed_skills:
            sid = req_skill["skill_id"]
            weight = float(req_skill["confidence"])
            status = status_by_user_skill.get((student.id, sid))
            if status is None:
                missing_skills.append(req_skill["skill_name"])
                continue

            level = STATUS_LEVELS.get(status, 0.0)
            if level <= 0.0:
                missing_skills.append(req_skill["skill_name"])
                continue

            weighted_sum += weight * level
            matched_count += 1
            ev_types = sorted(ev_types_by_user_skill.get((student.id, sid), set()))
            ev_note = f" ({', '.join(ev_types)})" if ev_types else ""
            reasons.append(
                f"{req_skill['skill_name']}: {STATUS_LABELS[status]} (level {level}){ev_note}"
            )

        if matched_count == 0:
            continue

        match_score = round(weighted_sum / total_weight, 4)
        match_score_pct = round(match_score * 100.0, 2)

        contact_req = contact_by_student.get(student.id)
        contact_status = contact_req.status if contact_req else None

        prof = profiles_by_id.get(student.id)
        if prof and prof.full_name and prof.full_name.strip():
            display_label = prof.full_name.strip()
        elif prof and prof.username and prof.username.strip():
            display_label = prof.username.strip()
        else:
            display_label = student.email.split("@", 1)[0]

        contact_details = None
        if contact_status == "accepted":
            contact_details = {
                "email": student.email,
                "username": prof.username if prof else None,
            }

        candidates.append(
            {
                "student_id": student.id,
                "anonymous_label": display_label,
                "display_name": display_label,
                "username": prof.username if prof else None,
                "area": prof.area if prof else None,
                "match_score": match_score,
                "match_score_pct": match_score_pct,
                "matched_count": matched_count,
                "required_count": len(parsed_skills),
                "reasons": reasons,
                "missing_skills": missing_skills,
                "contact_status": contact_status,
                "contact_details": contact_details,
            }
        )

    candidates.sort(
        key=lambda c: (-c["match_score_pct"], -c["matched_count"], c["student_id"])
    )
    limited = candidates[:limit]
    for idx, cand in enumerate(limited, start=1):
        cand["rank"] = idx

    return {
        "parsed_skills": parsed_skills,
        "candidates": limited,
        "total_matches": len(candidates),
    }


def send_contact_request(
    recruiter_id: int,
    student_id: int,
) -> tuple[ContactRequest | None, str | None]:
    """Create a pending contact request from a recruiter to a student."""
    student = db.session.get(User, student_id)
    if student is None or student.role != "student":
        return None, "Target student not found."

    existing = ContactRequest.query.filter_by(
        recruiter_id=recruiter_id, student_id=student_id
    ).first()
    if existing is not None:
        if existing.status == "declined":
            existing.status = "pending"
            db.session.commit()
            return existing, None
        return existing, f"Contact request already {existing.status}."

    req = ContactRequest(
        recruiter_id=recruiter_id,
        student_id=student_id,
        status="pending",
    )
    db.session.add(req)
    db.session.commit()
    return req, None


def respond_to_contact_request(
    student_id: int,
    request_id: int,
    decision: str,
) -> tuple[ContactRequest | None, str | None]:
    """Allow a student to accept or decline an incoming contact request."""
    req = db.session.get(ContactRequest, request_id)
    if req is None or req.student_id != student_id:
        return None, "Contact request not found."

    normalized = (decision or "").strip().lower()
    if normalized == "accept":
        normalized = "accepted"
    elif normalized == "decline":
        normalized = "declined"

    if normalized not in ("accepted", "declined"):
        return None, f"Invalid decision. Must be one of: {', '.join(CONTACT_REQUEST_STATUSES[1:])}."

    req.status = normalized
    db.session.commit()
    return req, None


def get_student_contact_requests(student_id: int) -> list[dict]:
    """Return incoming recruiter contact requests for a student's inbox."""
    rows = (
        db.session.query(ContactRequest, User)
        .join(User, User.id == ContactRequest.recruiter_id)
        .filter(ContactRequest.student_id == student_id)
        .order_by(ContactRequest.created_at.desc(), ContactRequest.id.desc())
        .all()
    )
    return [
        {
            "id": req.id,
            "recruiter_id": req.recruiter_id,
            "recruiter_email": recruiter.email,
            "status": req.status,
            "created_at": req.created_at,
        }
        for req, recruiter in rows
    ]


def get_recruiter_sent_requests(recruiter_id: int) -> list[dict]:
    """Return requests sent by a recruiter, hiding contact info unless accepted."""
    rows = (
        db.session.query(ContactRequest, User)
        .join(User, User.id == ContactRequest.student_id)
        .filter(ContactRequest.recruiter_id == recruiter_id)
        .order_by(ContactRequest.created_at.desc(), ContactRequest.id.desc())
        .all()
    )
    profiles = {p.user_id: p for p in StudentProfile.query.all()}

    items = []
    for req, student in rows:
        accepted = req.status == "accepted"
        prof = profiles.get(student.id)
        display_label = (
            prof.full_name.strip()
            if prof and prof.full_name and prof.full_name.strip()
            else (prof.username if prof and prof.username else student.email.split("@", 1)[0])
        )
        items.append(
            {
                "id": req.id,
                "student_id": student.id,
                "candidate_label": display_label,
                "status": req.status,
                "contact_details": (
                    {
                        "email": student.email,
                        "username": prof.username if prof else None,
                    }
                    if accepted
                    else None
                ),
            }
        )
    return items
