"""HTTP and JSON API routes for the recruiter module.

Routes handle HTTP, validation, and rendering only; business logic belongs in services.py.
"""

from flask import flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from app.auth.decorators import role_required
from app.extensions import limiter
from app.recruiter import bp
from app.recruiter.services import (
    get_recruiter_sent_requests,
    rank_candidates_for_requirement,
    respond_to_contact_request,
    send_contact_request,
)


@bp.route("/recruiter/search", methods=["GET", "POST"])
@role_required("recruiter")
def search():
    requirement_text = ""
    results = None
    if request.method == "POST":
        requirement_text = (request.form.get("requirement_text") or "").strip()
        results = rank_candidates_for_requirement(
            requirement_text,
            recruiter_id=current_user.id,
            use_llm=False,
        )

    sent_requests = get_recruiter_sent_requests(current_user.id)
    return render_template(
        "recruiter/search.html",
        requirement_text=requirement_text,
        results=results,
        sent_requests=sent_requests,
    )


@bp.post("/api/recruiter/search")
@role_required("recruiter")
@limiter.limit("60 per minute")
def api_recruiter_search():
    payload = request.get_json(silent=True) or {}
    requirement_text = str(payload.get("requirement_text") or "").strip()
    if not requirement_text:
        return jsonify({"error": "requirement_text is required"}), 400

    results = rank_candidates_for_requirement(
        requirement_text,
        recruiter_id=current_user.id,
        use_llm=bool(payload.get("use_llm", False)),
    )
    return jsonify(results), 200


@bp.post("/api/recruiter/contact")
@role_required("recruiter")
@limiter.limit("60 per minute")
def api_recruiter_contact():
    if request.is_json:
        payload = request.get_json(silent=True) or {}
        student_id = payload.get("student_id")
        if not isinstance(student_id, int):
            return jsonify({"error": "Integer student_id is required"}), 400
        req, error = send_contact_request(current_user.id, student_id)
        if error and req is None:
            return jsonify({"error": error}), 404
        return (
            jsonify(
                {
                    "request_id": req.id,
                    "student_id": req.student_id,
                    "status": req.status,
                    "message": error or "Contact request sent.",
                }
            ),
            201 if not error else 200,
        )

    student_id = request.form.get("student_id", type=int)
    if student_id is None:
        flash("Invalid student selection.", "error")
        return redirect(url_for("recruiter.search"))

    req, error = send_contact_request(current_user.id, student_id)
    if error and req is None:
        flash(error, "error")
    elif error:
        flash(error, "info")
    else:
        flash(f"Contact request sent to Candidate #{student_id}.", "success")
    return redirect(url_for("recruiter.search"))


@bp.post("/api/me/contact-requests/<int:request_id>/respond")
@role_required("student")
def api_respond_contact_request(request_id: int):
    if request.is_json:
        payload = request.get_json(silent=True) or {}
        decision = str(payload.get("decision") or payload.get("status") or "")
        req, error = respond_to_contact_request(
            current_user.id, request_id, decision
        )
        if error:
            return jsonify({"error": error}), 404 if "not found" in error.lower() else 400
        return (
            jsonify(
                {
                    "request_id": req.id,
                    "status": req.status,
                }
            ),
            200,
        )

    decision = request.form.get("decision", "")
    _req, error = respond_to_contact_request(current_user.id, request_id, decision)
    if error:
        flash(error, "error")
    else:
        flash(f"Contact request {decision}.", "success")
    return redirect(url_for("skills.student_dashboard"))
