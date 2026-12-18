"""HTTP and JSON API routes for the analytics module.

Routes handle HTTP, validation, and rendering only; business logic belongs in services.py.
"""

from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from app.analytics import bp
from app.analytics.services import (
    get_college_aggregate_analytics,
    get_college_profile_data,
    update_college_profile,
)
from app.auth.decorators import role_required


@bp.get("/college/dashboard")
@role_required("college_admin")
def college_dashboard():
    requested_id = request.args.get("college_id", type=int)
    if current_user.college_id is not None:
        if requested_id is not None and requested_id != current_user.college_id:
            abort(403)
        analytics = get_college_aggregate_analytics(
            college_id=current_user.college_id,
            allow_fallback_first=False,
        )
    else:
        analytics = get_college_aggregate_analytics(
            college_id=requested_id,
            allow_fallback_first=False,
        )

    return render_template(
        "college/dashboard.html",
        analytics=analytics,
        college_profile=get_college_profile_data(current_user),
    )


@bp.route("/college/profile", methods=["GET", "POST"])
@role_required("college_admin")
def college_profile():
    if request.method == "POST":
        college_name = request.form.get("college_name", "")
        min_group_size = request.form.get("min_group_size", type=int) or 5
        _college, error = update_college_profile(
            current_user,
            college_name=college_name,
            min_group_size=min_group_size,
        )
        if error:
            flash(error, "error")
            return render_template(
                "college/profile.html",
                profile=get_college_profile_data(current_user),
            ), 400
        flash("College profile saved.", "success")
        return redirect(url_for("analytics.college_dashboard"))

    return render_template(
        "college/profile.html",
        profile=get_college_profile_data(current_user),
    )


@bp.get("/api/college/analytics")
@role_required("college_admin")
def api_college_analytics():
    requested_id = request.args.get("college_id", type=int)
    if current_user.college_id is not None:
        if requested_id is not None and requested_id != current_user.college_id:
            return jsonify({"error": "Access denied: you can only view your own college."}), 403
        target_id = current_user.college_id
    else:
        target_id = requested_id

    analytics = get_college_aggregate_analytics(
        college_id=target_id,
        allow_fallback_first=False,
    )
    return jsonify(analytics), 200
