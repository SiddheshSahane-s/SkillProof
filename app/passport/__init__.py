"""passport blueprint package."""

from flask import Blueprint

bp = Blueprint("passport", __name__)

from app.passport import routes  # noqa: E402, F401
