"""skills blueprint package."""

from flask import Blueprint

bp = Blueprint("skills", __name__)

from app.skills import routes  # noqa: E402, F401
