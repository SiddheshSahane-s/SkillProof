"""HTTP routes for the assistant module.

Routes handle HTTP and rendering only; business logic belongs in services.py.
"""

from flask import jsonify, request
from flask_login import current_user

from app.assistant import bp
from app.assistant.services import explain_computed_report
from app.auth.decorators import role_required
from app.extensions import limiter
from app.gap_engine.services import compute_role_gap_report, get_available_roles


@bp.post("/api/assistant/explain")
@role_required("student")
@limiter.limit("60 per minute")
def api_assistant_explain():
    payload = request.get_json(silent=True) or {}
    question = str(payload.get("question") or "")
    report = payload.get("report")

    if not isinstance(report, dict) or "role_fit_pct" not in report:
        roles = get_available_roles()
        role = str(payload.get("role") or (roles[0] if roles else "Data Analyst"))
        report = compute_role_gap_report(current_user.id, role)

    result = explain_computed_report(report, question=question)
    return jsonify(result), 200
