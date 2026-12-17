"""scoring blueprint package."""

from flask import Blueprint

bp = Blueprint("scoring", __name__)

from app.scoring import routes  # noqa: E402, F401
