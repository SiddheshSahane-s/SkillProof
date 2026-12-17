"""HTTP and JSON API routes for the analytics module.

Routes handle HTTP, validation, and rendering only; business logic belongs in services.py.
"""

from flask import jsonify, render_template, request

from app.analytics import bp
from app.analytics.services import get_college_aggregate_analytics, list_colleges
from app.auth.decorators import role_required


@bp.get("/college/dashboard")
@role_required("college_admin")
def college_dashboard():
    college_id = request.args.get("college_id", type=int)
    colleges = list_colleges()
    analytics = get_college_aggregate_analytics(college_id=college_id)
    return render_template(
        "college/dashboard.html",
        colleges=colleges,
        analytics=analytics,
    )


@bp.get("/api/college/analytics")
@role_required("college_admin")
def api_college_analytics():
    college_id = request.args.get("college_id", type=int)
    analytics = get_college_aggregate_analytics(college_id=college_id)
    return jsonify(analytics), 200
