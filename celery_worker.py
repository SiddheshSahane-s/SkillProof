"""Celery worker entrypoint."""

from dotenv import load_dotenv

load_dotenv()

from app import create_app  # noqa: E402

flask_app = create_app()
celery = flask_app.extensions["celery"]
