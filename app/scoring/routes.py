"""HTTP routes for the scoring module.

Routes handle HTTP and rendering only; business logic belongs in services.py.
"""

from flask import jsonify
from flask_login import current_user

from app.auth.decorators import role_required
from app.scoring import bp
from app.scoring.services import get_user_points_summary


@bp.get("/api/me/points")
@role_required("student")
def api_my_points():
    summary = get_user_points_summary(current_user.id)
    return jsonify(summary), 200
