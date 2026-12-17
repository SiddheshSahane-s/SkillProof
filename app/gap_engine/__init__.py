"""gap_engine blueprint package."""

from flask import Blueprint

bp = Blueprint("gap_engine", __name__)

from app.gap_engine import routes  # noqa: E402, F401
