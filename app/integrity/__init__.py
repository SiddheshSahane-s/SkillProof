"""integrity blueprint package."""

from flask import Blueprint

bp = Blueprint("integrity", __name__)

from app.integrity import routes  # noqa: E402, F401
