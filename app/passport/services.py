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

    job_demand_by_skill: dict[int, float] = {
        item["skill_id"]: float(item.get("demand_pct", 0.0))
        for item in (gap_report.get("strengths", []) + gap_report.get("gaps", []))
    }
    has_job_requirements = bool(job_demand_by_skill)

    verified_skills = []
    for us, skill in verified_rows:
        matches_job = (skill.id in job_demand_by_skill) if has_job_requirements else True
        job_demand_pct = job_demand_by_skill.get(skill.id, 0.0)
        hide_key = f"skill:{skill.id}"
        if apply_visibility and (
            hide_key in hidden or ("other_skills" in hidden and not matches_job)
        ):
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
                "matches_job": matches_job,
                "job_demand_pct": job_demand_pct,
                "evidence": ev_entries,
                "integrity_summary": (
                    "Hidden by candidate"
                    if apply_visibility and "integrity_details" in hidden
                    else integrity_summary
                ),
                "hide_key": hide_key,
            }
        )

    verified_skills.sort(
        key=lambda sk: (not sk["matches_job"], -sk["job_demand_pct"], sk["skill_name"])
    )
    job_matched_skills = [sk for sk in verified_skills if sk["matches_job"]]
    additional_skills = [sk for sk in verified_skills if not sk["matches_job"]]

    if profile and profile.full_name and profile.full_name.strip():
        candidate_label = profile.full_name.strip()
    elif profile and profile.username and profile.username.strip():
        candidate_label = profile.username.strip()
    elif user:
        candidate_label = user.email.split("@", 1)[0]
    else:
        candidate_label = f"Learner #{user_id}"

    gaps = (
        []
        if (apply_visibility and "gaps" in hidden)
        else gap_report.get("gaps", [])
    )

    return {
        "passport_id": passport.id,
        "user_id": user_id,
        "token": passport.token,
        "job_ref": passport.job_ref,
        "created_at": passport.created_at,
        "candidate_label": candidate_label,
        "username": profile.username if profile else None,
        "bio": profile.bio if profile else None,
        "avatar_filename": profile.avatar_filename if profile else None,
        "github_username": profile.github_username if profile else None,
        "linkedin_url": profile.linkedin_url if profile else None,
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
        "role_strengths": gap_report.get("strengths", []),
        "verified_points": (
            None
            if (apply_visibility and "points" in hidden)
            else points_summary.get("verified_points", 0.0)
        ),
        "verified_skills": verified_skills,
        "job_matched_skills": job_matched_skills,
        "additional_skills": additional_skills,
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


def _load_pdf_font(size: int, *, bold: bool = False):
    from PIL import ImageFont

    candidates = (
        ["arialbd.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"]
        if bold
        else ["arial.ttf", "segoeui.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"]
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def _render_pillow_pdf(report: dict, verify_url: str) -> bytes:
    """Styled high-DPI Skill Passport PDF rendered via Pillow when WeasyPrint is unavailable."""
    from pathlib import Path
    import qrcode
    from PIL import Image, ImageDraw

    width, height = 1240, 1754  # 150 DPI A4
    img = Image.new("RGB", (width, height), "#f8fafc")
    draw = ImageDraw.Draw(img)

    font_h1 = _load_pdf_font(34, bold=True)
    font_h2 = _load_pdf_font(22, bold=True)
    font_title = _load_pdf_font(20, bold=True)
    font_body = _load_pdf_font(17, bold=False)
    font_small = _load_pdf_font(14, bold=False)
    font_badge = _load_pdf_font(14, bold=True)

    # Top brand header banner
    margin = 60
    draw.rounded_rectangle(
        [margin, 50, width - margin, 320],
        radius=26,
        fill="#1e1b4b",
        outline="#312e81",
        width=2,
    )

    # Candidate avatar or initials badge
    avatar_box = [margin + 36, 95, margin + 156, 215]
    avatar_loaded = False
    if report.get("avatar_filename"):
        avatar_path = Path("instance") / "avatars" / str(report["user_id"]) / str(report["avatar_filename"])
        if avatar_path.exists():
            try:
                av = Image.open(avatar_path).convert("RGB").resize((120, 120))
                img.paste(av, (avatar_box[0], avatar_box[1]))
                avatar_loaded = True
            except Exception:
                avatar_loaded = False
    if not avatar_loaded:
        draw.rounded_rectangle(avatar_box, radius=24, fill="#4338ca", outline="#818cf8", width=2)
        initial = (report["candidate_label"][:1] or "S").upper()
        draw.text((margin + 78, 130), initial, fill="#ffffff", font=_load_pdf_font(44, bold=True))

    # Verified badge + header identity
    draw.rounded_rectangle([margin + 184, 88, margin + 410, 118], radius=14, fill="#065f46", outline="#34d399", width=1)
    draw.text((margin + 200, 95), "LIVE SIGNATURE VERIFIED", fill="#d1fae5", font=font_badge)

    draw.text((margin + 184, 134), report["candidate_label"][:34], fill="#ffffff", font=font_h1)
    draw.text((margin + 184, 182), f"Target Role: {report['job_ref']}"[:52], fill="#c7d2fe", font=font_title)

    sub_parts = []
    if report.get("username"):
        sub_parts.append(f"@{report['username']}")
    if report.get("college_name"):
        sub_parts.append(f"{report['college_name']} ({report['college_verification_label']})")
    if report.get("location"):
        sub_parts.append(report["location"])
    if sub_parts:
        draw.text((margin + 184, 218), "  |  ".join(sub_parts)[:72], fill="#a5b4fc", font=font_small)

    draw.text((margin + 184, 256), f"Verify live: {verify_url}"[:75], fill="#e0e7ff", font=font_small)

    # QR block on right inside banner
    qr = qrcode.QRCode(box_size=5, border=2)
    qr.add_data(verify_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="#0f172a", back_color="#ffffff").convert("RGB").resize((170, 170))
    qr_x = width - margin - 208
    draw.rounded_rectangle([qr_x - 12, 78, qr_x + 182, 272], radius=18, fill="#ffffff")
    img.paste(qr_img, (qr_x, 90))

    # Metric summary strip
    y = 350
    card_w = (width - margin * 2 - 36) // 3
    metrics = [
        ("ROLE MATCH SCORE", f"{report['match_score_pct']}%", f"Across {report.get('jobs_analyzed', 0)} market roles"),
        (
            "VERIFIED POINTS",
            f"{report['verified_points']} pts" if report["verified_points"] is not None else "Hidden",
            "Verified skills only",
        ),
        (
            "ROLE-MATCHED SKILLS",
            f"{len(report['job_matched_skills'])} / {len(report['verified_skills'])}",
            "Tailored to target role",
        ),
    ]
    for idx, (label, value, sub) in enumerate(metrics):
        cx = margin + idx * (card_w + 18)
        draw.rounded_rectangle([cx, y, cx + card_w, y + 115], radius=18, fill="#ffffff", outline="#cbd5e1", width=2)
        draw.text((cx + 22, y + 18), label, fill="#64748b", font=font_badge)
        draw.text((cx + 22, y + 44), value, fill="#312e81", font=font_h1)
        draw.text((cx + 22, y + 86), sub, fill="#64748b", font=font_small)

    y += 148
    draw.text((margin, y), f"Verified Skills for {report['job_ref']}"[:56], fill="#0f172a", font=font_h2)
    draw.line([margin, y + 34, width - margin, y + 34], fill="#cbd5e1", width=2)
    y += 50

    if report["verified_skills"]:
        col_w = (width - margin * 2 - 20) // 2
        card_h = 128
        for idx, sk in enumerate(report["verified_skills"][:10]):
            col = idx % 2
            row = idx // 2
            cy = y + row * (card_h + 16)
            if cy + card_h > height - 290:
                break
            cx = margin + col * (col_w + 20)
            outline_col = "#6366f1" if sk.get("matches_job") else "#cbd5e1"
            fill_col = "#eef2ff" if sk.get("matches_job") else "#ffffff"
            draw.rounded_rectangle([cx, cy, cx + col_w, cy + card_h], radius=16, fill=fill_col, outline=outline_col, width=2)
            draw.text((cx + 20, cy + 16), sk["skill_name"][:28], fill="#0f172a", font=font_title)

            # Status pill
            pill_text = sk["status_label"].upper()
            draw.rounded_rectangle([cx + col_w - 175, cy + 14, cx + col_w - 16, cy + 42], radius=12, fill="#d1fae5", outline="#6ee7b7", width=1)
            draw.text((cx + col_w - 164, cy + 20), pill_text[:18], fill="#065f46", font=font_small)

            pts_str = f"{sk['points']} pts" if report["verified_points"] is not None else "Points hidden"
            demand_note = f"  |  {sk['job_demand_pct']}% JDs" if sk.get("job_demand_pct") else "  |  Bonus skill"
            draw.text((cx + 20, cy + 52), f"{sk['domain']}  |  {pts_str}{demand_note}"[:56], fill="#475569", font=font_small)
            draw.text((cx + 20, cy + 82), sk["integrity_summary"][:62], fill="#64748b", font=font_small)

        rows_drawn = min(5, (len(report["verified_skills"][:10]) + 1) // 2)
        y += rows_drawn * (card_h + 16) + 20
    else:
        draw.rounded_rectangle([margin, y, width - margin, y + 64], radius=14, fill="#ffffff", outline="#cbd5e1", width=1)
        draw.text((margin + 20, y + 20), "No visible verified skills on this passport.", fill="#64748b", font=font_body)
        y += 88

    if report["gaps"] and y < height - 220:
        draw.text((margin, y), "Remaining Role Gaps", fill="#0f172a", font=font_h2)
        draw.line([margin, y + 34, width - margin, y + 34], fill="#cbd5e1", width=2)
        y += 48
        for g in report["gaps"][:6]:
            if y > height - 110:
                break
            draw.rounded_rectangle([margin, y, width - margin, y + 40], radius=10, fill="#fff1f2", outline="#fecdd3", width=1)
            draw.text(
                (margin + 18, y + 10),
                f"{g['skill_name']} ({g['verified_status_label']})  —  Gap {g['gap']}  |  Market Demand {g['demand_pct']}%"[:88],
                fill="#881337",
                font=font_small,
            )
            y += 48

    # Footer
    draw.line([margin, height - 72, width - margin, height - 72], fill="#cbd5e1", width=1)
    draw.text(
        (margin, height - 52),
        f"SkillProof Verifiable Credential  |  Passport #{report['passport_id']}  |  {verify_url}"[:105],
        fill="#64748b",
        font=font_small,
    )

    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=150.0)
    return buf.getvalue()
