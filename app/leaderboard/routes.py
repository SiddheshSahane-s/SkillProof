"""HTTP and JSON API routes for the leaderboard module.

Routes handle HTTP and rendering only; business logic belongs in services.py.
"""

from flask import flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from app.auth.decorators import role_required
from app.auth.models import StudentProfile
from app.extensions import db
from app.leaderboard import bp
from app.leaderboard.services import (
    VALID_SCOPES,
    query_leaderboard,
    rebuild_leaderboards,
    update_leaderboard_preferences,
)
from app.scoring.services import get_user_points_summary
from app.skills.models import Skill


@bp.get("/api/leaderboard")
def api_leaderboard():
    scope = request.args.get("scope", "global")
    skill = request.args.get("skill")
    domain = request.args.get("domain")
    location = request.args.get("location", "global")
    min_group_size = request.args.get("min_group_size", type=int)

    rebuild_leaderboards()
    viewer_id = current_user.id if current_user.is_authenticated else None
    data = query_leaderboard(
        scope=scope,
        skill=skill,
        domain=domain,
        location_key=location,
        min_group_size=min_group_size,
        viewer_user_id=viewer_id,
    )
    return jsonify(data), 200


@bp.route("/student/leaderboard", methods=["GET", "POST"])
@role_required("student")
def student_leaderboard():
    if request.method == "POST":
        opt_in = request.form.get("leaderboard_opt_in") == "on"
        username = request.form.get("username", "")
        _prof, error = update_leaderboard_preferences(
            current_user.id, opt_in=opt_in, username=username
        )
        if error:
            flash(error, "error")
        else:
            flash("Leaderboard preferences updated.", "success")
        return redirect(url_for("leaderboard.student_leaderboard"))

    scope = request.args.get("scope", "global")
    skill = request.args.get("skill")
    domain = request.args.get("domain")
    location = request.args.get("location", "global")

    rebuild_leaderboards()
    board = query_leaderboard(
        scope=scope,
        skill=skill,
        domain=domain,
        location_key=location,
        viewer_user_id=current_user.id,
    )
    points_summary = get_user_points_summary(current_user.id)
    profile = db.session.get(StudentProfile, current_user.id)
    skills = Skill.query.order_by(Skill.name.asc()).all()
    domains = sorted({s.domain for s in skills})

    return render_template(
        "student/leaderboard.html",
        board=board,
        points_summary=points_summary,
        profile=profile,
        scopes=VALID_SCOPES,
        selected_scope=scope,
        selected_skill=skill or "",
        selected_domain=domain or "",
        selected_location=location,
        skills=skills,
        domains=domains,
    )
