"""HTTP and JSON API routes for the gap_engine module.

Routes handle HTTP and rendering only; business logic belongs in services.py.
"""

from flask import jsonify, render_template, request
from flask_login import current_user

from app.auth.decorators import role_required
from app.gap_engine import bp
from app.gap_engine.services import (
    compute_role_gap_report,
    compute_skill_demand,
    get_available_roles,
)


@bp.get("/api/jobs/demand")
def job_skill_demand():
    role = request.args.get("role")
    min_confidence = request.args.get("min_confidence", default=0.0, type=float)
    demand = compute_skill_demand(role, min_confidence=min_confidence)
    return jsonify({"role": role, "skills": demand}), 200


@bp.get("/api/me/gap")
@role_required("student")
def api_my_gap():
    roles = get_available_roles()
    role = request.args.get("role") or (roles[0] if roles else "Data Analyst")
    report = compute_role_gap_report(current_user.id, role)
    return jsonify(report), 200


@bp.get("/student/gaps")
@role_required("student")
def student_gaps():
    roles = get_available_roles()
    selected_role = request.args.get("role") or (roles[0] if roles else "Data Analyst")
    report = compute_role_gap_report(current_user.id, selected_role)
    return render_template(
        "student/gaps.html",
        report=report,
        roles=roles,
        selected_role=selected_role,
    )
