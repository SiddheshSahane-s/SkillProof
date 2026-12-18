"""HTTP and JSON API routes for the integrity module.

Routes handle HTTP, validation, and rendering only; business logic belongs in services.py.
"""

from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from app.auth.decorators import role_required
from app.evidence.models import Evidence
from app.extensions import db
from app.integrity import bp
from app.integrity.services import (
    enqueue_integrity_check,
    generate_viva_questions,
    get_student_integrity_flags,
    get_task_status,
    submit_viva_answers,
)


@bp.get("/student/integrity")
@role_required("student")
def student_integrity():
    items = get_student_integrity_flags(current_user.id)
    return render_template("student/integrity.html", items=items)


@bp.get("/student/viva/<int:evidence_id>")
@role_required("student")
def student_viva(evidence_id: int):
    viva_data, error = generate_viva_questions(current_user.id, evidence_id)
    if error:
        abort(404)
    return render_template("student/viva.html", viva=viva_data)


@bp.get("/api/me/flags")
@role_required("student")
def api_my_flags():
    items = get_student_integrity_flags(current_user.id)
    return jsonify({"items": items}), 200


@bp.post("/api/integrity/check/<int:evidence_id>")
@role_required("student")
def api_run_integrity_check(evidence_id: int):
    evidence = db.session.get(Evidence, evidence_id)
    if evidence is None or evidence.user_id != current_user.id:
        return jsonify({"error": "Evidence record not found"}), 404

    payload = request.get_json(silent=True) or {}
    files = payload.get("files") if isinstance(payload.get("files"), dict) else None
    result = enqueue_integrity_check(evidence_id, files=files)
    status_code = 202 if result.get("state") == "PENDING" else 200
    return jsonify(result), status_code


@bp.get("/api/tasks/<task_id>/status")
@role_required("student")
def api_task_status(task_id: str):
    return jsonify(get_task_status(task_id)), 200


@bp.get("/api/viva/<int:evidence_id>")
@role_required("student")
def api_get_viva(evidence_id: int):
    viva_data, error = generate_viva_questions(current_user.id, evidence_id)
    if error:
        return jsonify({"error": error}), 404
    return jsonify(viva_data), 200


@bp.post("/api/viva/<int:evidence_id>/answer")
@role_required("student")
def api_answer_viva(evidence_id: int):
    if request.is_json:
        payload = request.get_json(silent=True) or {}
        answers = payload.get("answers") or {}
        result, error = submit_viva_answers(current_user.id, evidence_id, answers)
        if error:
            return jsonify({"error": error}), 404
        return jsonify(result), 200

    answers = {
        "v1": request.form.get("v1", ""),
        "v2": request.form.get("v2", ""),
        "v3": request.form.get("v3", ""),
    }
    result, error = submit_viva_answers(current_user.id, evidence_id, answers)
    if error:
        abort(404)
    if result["viva_passed"]:
        pts = (result.get("points_award") or {}).get("points", 0)
        flash(
            f"Viva passed ({result['viva_score']}/100)! Evidence accepted and +{pts} points awarded.",
            "success",
        )
    else:
        flash(
            f"Viva score {result['viva_score']}/100 did not meet pass threshold (70/100). "
            "No points awarded yet — you can retry the viva anytime.",
            "warning",
        )
    return redirect(url_for("skills.student_skills"))
