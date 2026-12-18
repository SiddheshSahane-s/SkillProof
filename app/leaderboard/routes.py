"""HTTP and JSON API routes for the leaderboard module.

Routes handle HTTP and rendering only; business logic belongs in services.py.
"""

from flask import jsonify, render_template, request
from flask_login import current_user

from app.auth.decorators import role_required
from app.auth.models import StudentProfile
from app.extensions import db
from app.leaderboard import bp
from app.leaderboard.services import query_leaderboard, rebuild_leaderboards
from app.locations import DEFAULT_DISTRICT, DEFAULT_STATE, PUNE_AREAS
from app.scoring.services import get_user_points_summary
from app.skills.models import Skill

UI_SCOPES = (
    ("district", "Pune District (Maharashtra)"),
    ("area", "Pune Area"),
    ("state", "Maharashtra State"),
)


@bp.get("/api/leaderboard")
def api_leaderboard():
    scope = request.args.get("scope", "district")
    skill = request.args.get("skill")
    domain = request.args.get("domain")
    location = request.args.get("location")
    if not location:
        location = DEFAULT_STATE if scope == "state" else DEFAULT_DISTRICT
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


@bp.get("/student/leaderboard")
@role_required("student")
def student_leaderboard():
    profile = db.session.get(StudentProfile, current_user.id)
    scope = request.args.get("scope", "district")
    if scope not in ("area", "district", "state"):
        scope = "district"

    selected_area = request.args.get("area") or (profile.area if profile and profile.area else PUNE_AREAS[0])
    skill = request.args.get("skill")
    domain = request.args.get("domain")

    if scope == "area":
        location_key = selected_area
    elif scope == "state":
        location_key = DEFAULT_STATE
    else:
        location_key = DEFAULT_DISTRICT

    rebuild_leaderboards()
    board = query_leaderboard(
        scope=scope,
        skill=skill,
        domain=domain,
        location_key=location_key,
        viewer_user_id=current_user.id,
    )
    points_summary = get_user_points_summary(current_user.id)
    skills = Skill.query.order_by(Skill.name.asc()).all()
    domains = sorted({s.domain for s in skills})

    return render_template(
        "student/leaderboard.html",
        board=board,
        points_summary=points_summary,
        profile=profile,
        ui_scopes=UI_SCOPES,
        pune_areas=PUNE_AREAS,
        selected_scope=scope,
        selected_area=selected_area,
        selected_skill=skill or "",
        selected_domain=domain or "",
        skills=skills,
        domains=domains,
        state_name=DEFAULT_STATE,
        district_name=DEFAULT_DISTRICT,
    )
