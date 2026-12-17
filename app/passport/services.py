"""Business logic for the passport module.

Job-specific Skill Passports using verified skills only, student-controlled
hidden_items, HMAC-signed itsdangerous tokens, QR codes, live verification,
and PDF export.
"""

import base64
import io

from flask import current_app, has_app_context, render_template
from itsdangerous import BadSignature, URLSafeSerializer

from app.auth.models import StudentProfile
from app.auth.services import get_student_onboarding_status
from app.evidence.models import Evidence
from app.extensions import db
from app.gap_engine.services import compute_role_gap_report
from app.integrity.models import IntegrityFlag
from app.passport.models import Passport
from app.scoring.services import get_user_points_summary
from app.skills.models import Skill, UserSkill
from app.skills.services import STATUS_LABELS

PASSPORT_SALT = "skillproof-passport-v1"


def _get_serializer() -> URLSafeSerializer:
    key = "dev-insecure-passport-key-change-me"
    if has_app_context():
        key = (
            current_app.config.get("PASSPORT_SIGNING_KEY")
            or current_app.config.get("SECRET_KEY")
            or key
        )
    return URLSafeSerializer(key, salt=PASSPORT_SALT)


def sign_passport_token(passport_id: int, user_id: int) -> str:
    """Create a deterministic HMAC-signed token for a passport ID."""
    serializer = _get_serializer()
    return serializer.dumps({"passport_id": int(passport_id), "user_id": int(user_id)})


def verify_passport_token(token: str) -> Passport | None:
    """Verify HMAC token signature and confirm live matching Passport in database."""
    if not token or not isinstance(token, str):
        return None
    serializer = _get_serializer()
    try:
        payload = serializer.loads(token)
    except BadSignature:
        return None

    passport_id = payload.get("passport_id")
    user_id = payload.get("user_id")
    if not isinstance(passport_id, int) or not isinstance(user_id, int):
        return None

    passport = db.session.get(Passport, passport_id)
    if passport is None or passport.user_id != user_id or passport.token != token:
        return None
    return passport


def create_passport(
    user_id: int,
    *,
    job_ref: str,
    hidden_items: list[str] | None = None,
) -> tuple[Passport | None, str | None]:
    """Create and persist a signed job-specific Skill Passport."""
    clean_job_ref = (job_ref or "").strip()
    if not clean_job_ref:
        return None, "Target role / job reference is required."

    cleaned_hidden = sorted(
        {str(item).strip() for item in (hidden_items or []) if str(item).strip()}
    )
    passport = Passport(
        user_id=user_id,
        job_ref=clean_job_ref[:255],
        token="pending",
        hidden_items=cleaned_hidden,
    )
    db.session.add(passport)
    db.session.flush()

    passport.token = sign_passport_token(passport.id, user_id)
    db.session.commit()
    return passport, None


def update_passport_visibility(
    user_id: int,
    passport_id: int,
    hidden_items: list[str],
) -> tuple[Passport | None, str | None]:
    """Update student-controlled hidden_items visibility settings."""
    passport = db.session.get(Passport, passport_id)
    if passport is None or passport.user_id != user_id:
        return None, "Passport not found."

    passport.hidden_items = sorted(
        {str(item).strip() for item in (hidden_items or []) if str(item).strip()}
    )
    db.session.commit()
    return passport, None


def generate_qr_data_uri(target_url: str) -> str:
    """Render a QR code PNG as a base64 data URI for target_url."""
    import qrcode

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=2,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def build_passport_report(
    passport: Passport,
    *,
    apply_visibility: bool = True,
) -> dict:
    """Assemble live database-backed Skill Passport data for a Passport record.

    Uses verified skills only (unverified skills are excluded).
    """
    user_id = passport.user_id
    hidden = set(passport.hidden_items or []) if apply_visibility else set()

    profile = db.session.get(StudentProfile, user_id)
    from app.auth.models import User

    user = db.session.get(User, user_id)
    onboarding = get_student_onboarding_status(user) if user else {}
    gap_report = compute_role_gap_report(user_id, passport.job_ref)
    points_summary = get_user_points_summary(user_id)

    # Verified skills only (Golden Rule 2)
    verified_rows = (
        db.session.query(UserSkill, Skill)
        .join(Skill, Skill.id == UserSkill.skill_id)
        .filter(UserSkill.user_id == user_id, UserSkill.status != "unverified")
        .order_by(Skill.name.asc())
        .all()
    )

    all_evidence = (
        Evidence.query.filter_by(user_id=user_id)
        .order_by(Evidence.created_at.desc(), Evidence.id.desc())
        .all()
    )
    ev_by_skill: dict[int, list[Evidence]] = {}
    for ev in all_evidence:
        ev_by_skill.setdefault(ev.skill_id, []).append(ev)

    flags_by_ev: dict[int, list[IntegrityFlag]] = {}
    ev_ids = [ev.id for ev in all_evidence]
    if ev_ids:
        for flag in IntegrityFlag.query.filter(
            IntegrityFlag.evidence_id.in_(ev_ids)
        ).all():
            flags_by_ev.setdefault(flag.evidence_id, []).append(flag)

    verified_skills = []
    for us, skill in verified_rows:
        hide_key = f"skill:{skill.id}"
        if apply_visibility and hide_key in hidden:
            continue

        skill_evs = ev_by_skill.get(skill.id, [])
        accepted_evs = [e for e in skill_evs if e.accepted]
        flagged_evs = [e for e in skill_evs if not e.accepted and flags_by_ev.get(e.id)]

        ev_entries = []
        for e in accepted_evs:
            ev_hide_key = f"evidence:{e.id}"
            if apply_visibility and ev_hide_key in hidden:
                continue
            payload = e.payload or {}
            ev_entries.append(
                {
                    "id": e.id,
                    "type": e.type,
                    "accepted": True,
                    "viva_passed": bool(payload.get("viva_passed", False)),
                    "hide_key": ev_hide_key,
                }
            )

        integrity_summary = (
            "All submitted evidence accepted (no active flags)"
            if not flagged_evs
            else f"{len(accepted_evs)} accepted; {len(flagged_evs)} prior attempt(s) not accepted (no penalty)"
        )

        verified_skills.append(
            {
                "skill_id": skill.id,
                "skill_name": skill.name,
                "domain": skill.domain,
                "status": us.status,
                "status_label": STATUS_LABELS.get(us.status, us.status),
                "points": points_summary["by_skill"].get(skill.id, 0.0),
                "evidence": ev_entries,
                "integrity_summary": (
                    "Hidden by candidate"
                    if apply_visibility and "integrity_details" in hidden
                    else integrity_summary
                ),
                "hide_key": hide_key,
            }
        )

    candidate_label = (
        profile.username
        if profile and profile.username
        else f"Candidate #{user_id}"
    )

    gaps = (
        []
        if (apply_visibility and "gaps" in hidden)
        else gap_report.get("gaps", [])
    )

    return {
        "passport_id": passport.id,
        "token": passport.token,
        "job_ref": passport.job_ref,
        "created_at": passport.created_at,
        "candidate_label": candidate_label,
        "college_verification_label": onboarding.get("college_verification_label"),
        "college_name": (
            None
            if (apply_visibility and "college" in hidden)
            else onboarding.get("college_name")
        ),
        "location": (
            None
            if (apply_visibility and "location" in hidden)
            else onboarding.get("location")
        ),
        "match_score_pct": gap_report.get("role_fit_pct", 0.0),
        "jobs_analyzed": gap_report.get("jobs_analyzed", 0),
        "verified_points": (
            None
            if (apply_visibility and "points" in hidden)
            else points_summary.get("verified_points", 0.0)
        ),
        "verified_skills": verified_skills,
        "gaps": gaps,
        "hidden_items": list(passport.hidden_items or []),
        "has_hidden_items": bool(passport.hidden_items),
    }


def render_passport_pdf(passport: Passport, verify_url: str) -> bytes:
    """Render live Skill Passport to PDF using WeasyPrint if available, else Pillow PDF."""
    report = build_passport_report(passport, apply_visibility=True)
    qr_uri = generate_qr_data_uri(verify_url)

    try:
        from weasyprint import HTML

        html = render_template(
            "passport/pdf.html",
            report=report,
            verify_url=verify_url,
            qr_uri=qr_uri,
        )
        return HTML(string=html).write_pdf()
    except Exception:
        return _render_pillow_pdf(report, verify_url)


def _render_pillow_pdf(report: dict, verify_url: str) -> bytes:
    """Pure-Python Pillow PDF fallback when WeasyPrint native libs are unavailable."""
    import qrcode
    from PIL import Image, ImageDraw, ImageFont

    width, height = 1240, 1754  # ~150 DPI A4
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    font_default = ImageFont.load_default()

    y = 70
    margin_x = 80

    def draw_line(text: str, step: int = 34, fill: str = "#0f172a"):
        nonlocal y
        if y < height - 80:
            draw.text((margin_x, y), text[:115], fill=fill, font=font_default)
            y += step

    draw_line("SKILLPROOF — VERIFIED SKILL PASSPORT (LIVE VERIFICATION)", step=42, fill="#3730a3")
    draw_line(f"Candidate: {report['candidate_label']}   |   Target Role: {report['job_ref']}", step=34)
    draw_line(
        f"Role Match Score: {report['match_score_pct']}%   |   Verified Points: {report['verified_points'] if report['verified_points'] is not None else 'Hidden'}",
        step=34,
    )
    if report.get("college_name"):
        draw_line(
            f"College: {report['college_name']} ({report['college_verification_label']})",
            step=34,
        )
    draw_line(f"Verify live online: {verify_url}", step=44, fill="#475569")

    draw_line("VERIFIED SKILLS (UNVERIFIED EXCLUDED)", step=32, fill="#1e293b")
    if report["verified_skills"]:
        for sk in report["verified_skills"][:16]:
            ev_str = ", ".join(e["type"] for e in sk["evidence"]) or "accepted proof"
            draw_line(
                f"  - {sk['skill_name']} [{sk['status_label']}] ({sk['points']} pts) | {ev_str} | {sk['integrity_summary']}",
                step=28,
            )
    else:
        draw_line("  - No visible verified skills on this passport.", step=28)

    y += 16
    draw_line("ROLE SKILL GAPS", step=32, fill="#1e293b")
    if report["gaps"]:
        for g in report["gaps"][:10]:
            draw_line(
                f"  - {g['skill_name']}: gap {g['gap']} (demand {g['demand_pct']}%, {g['verified_status_label']})",
                step=28,
            )
    else:
        draw_line("  - None visible.", step=28)

    # Paste QR code at top-right
    qr = qrcode.QRCode(box_size=5, border=2)
    qr.add_data(verify_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    qr_size = 210
    qr_img = qr_img.resize((qr_size, qr_size))
    img.paste(qr_img, (width - qr_size - 80, 65))

    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=150.0)
    return buf.getvalue()
