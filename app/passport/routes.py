"""HTTP routes for the passport module.

Routes handle HTTP and rendering only; business logic belongs in services.py.
"""

from flask import Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from app.auth.decorators import role_required
from app.extensions import db
from app.gap_engine.services import get_available_roles
from app.passport import bp
from app.passport.models import Passport
from app.passport.services import (
    build_passport_report,
    create_passport,
    generate_qr_data_uri,
    render_passport_pdf,
    update_passport_visibility,
    verify_passport_token,
)


@bp.route("/student/passport", methods=["GET", "POST"])
@role_required("student")
def student_passport():
    if request.method == "POST":
        job_ref = request.form.get("job_ref", "")
        hidden_items = request.form.getlist("hidden_items")
        passport, error = create_passport(
            current_user.id, job_ref=job_ref, hidden_items=hidden_items
        )
        if error:
            flash(error, "error")
        else:
            flash(f"Skill Passport created for '{passport.job_ref}'.", "success")
        return redirect(url_for("passport.student_passport"))

    roles = get_available_roles()
    passports = (
        Passport.query.filter_by(user_id=current_user.id)
        .order_by(Passport.created_at.desc(), Passport.id.desc())
        .all()
    )
    passport_cards = []
    for p in passports:
        verify_url = url_for("passport.verify_passport", token=p.token, _external=True)
        full_report = build_passport_report(p, apply_visibility=False)
        passport_cards.append(
            {
                "passport": p,
                "report": full_report,
                "verify_url": verify_url,
                "qr_uri": generate_qr_data_uri(verify_url),
            }
        )

    return render_template(
        "passport/manage.html",
        passport_cards=passport_cards,
        roles=roles,
    )


@bp.post("/student/passport/<int:passport_id>/visibility")
@role_required("student")
def update_visibility(passport_id: int):
    hidden_items = request.form.getlist("hidden_items")
    _passport, error = update_passport_visibility(
        current_user.id, passport_id, hidden_items
    )
    if error:
        abort(404)
    flash("Passport visibility updated.", "success")
    return redirect(url_for("passport.student_passport"))


@bp.get("/student/passport/<int:passport_id>/pdf")
@role_required("student")
def download_student_passport_pdf(passport_id: int):
    passport = db.session.get(Passport, passport_id)
    if passport is None or passport.user_id != current_user.id:
        abort(404)
    verify_url = url_for(
        "passport.verify_passport", token=passport.token, _external=True
    )
    pdf_bytes = render_passport_pdf(passport, verify_url)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="skillproof-passport-{passport.id}.pdf"'
        },
    )


@bp.get("/verify/<token>")
def verify_passport(token: str):
    passport = verify_passport_token(token)
    if passport is None:
        return render_template("passport/invalid.html"), 404

    verify_url = url_for("passport.verify_passport", token=token, _external=True)
    report = build_passport_report(passport, apply_visibility=True)
    qr_uri = generate_qr_data_uri(verify_url)
    return render_template(
        "passport/verify.html",
        report=report,
        verify_url=verify_url,
        qr_uri=qr_uri,
    )


@bp.get("/verify/<token>/pdf")
def verify_passport_pdf(token: str):
    passport = verify_passport_token(token)
    if passport is None:
        abort(404)
    verify_url = url_for("passport.verify_passport", token=token, _external=True)
    pdf_bytes = render_passport_pdf(passport, verify_url)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="skillproof-verified-{passport.id}.pdf"'
        },
    )
