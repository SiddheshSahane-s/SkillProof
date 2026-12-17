"""Flask extension instances and optional Celery / Migrate fallbacks."""

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import event
from sqlalchemy.engine import Engine

try:
    from flask_migrate import Migrate
except ImportError:  # pragma: no cover - local dev without Flask-Migrate installed

    class Migrate:  # type: ignore[no-redef]
        def init_app(self, app, db):
            return None


try:
    from celery import Celery, Task
except ImportError:  # pragma: no cover - local dev without Celery installed
    Celery = None
    Task = object

db = SQLAlchemy()
migrate = Migrate()
login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.session_protection = "strong"
csrf = CSRFProtect()
limiter = Limiter(key_func=get_remote_address)


class _LocalCeleryFallback:
    """Minimal fallback when Celery is not installed in a local SQLite dev env."""

    def __init__(self, name: str):
        self.name = name
        self.conf: dict = {}
        self.Task = object

    def set_default(self):
        return None


celery = Celery("skillproof") if Celery is not None else _LocalCeleryFallback("skillproof")


@event.listens_for(Engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _connection_record):
    """Ensure SQLite enforces foreign key constraints (cascade / restrict)."""
    module_name = type(dbapi_connection).__module__
    if module_name.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def init_celery(app):
    """Bind the Celery instance to the Flask application context."""
    if Celery is None:
        app.extensions["celery"] = celery
        return celery

    class FlaskTask(Task):
        def __call__(self, *args, **kwargs):
            with app.app_context():
                return self.run(*args, **kwargs)

    celery.Task = FlaskTask
    celery.conf.update(
        broker_url=app.config.get("CELERY_BROKER_URL"),
        result_backend=app.config.get("CELERY_RESULT_BACKEND"),
        broker_connection_retry_on_startup=True,
    )
    celery.set_default()
    app.extensions["celery"] = celery
    return celery
