"""assistant blueprint package."""

from flask import Blueprint

bp = Blueprint("assistant", __name__)

from app.assistant import routes  # noqa: E402, F401
