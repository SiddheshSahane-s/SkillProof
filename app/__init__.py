"""SkillProof Flask application factory."""

import os

from flask import Flask, jsonify, render_template
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Config, ProductionConfig
from app.extensions import csrf, db, init_celery, limiter, login_manager, migrate


def create_app(config_class=None):
    """Create and configure the Flask application instance."""
    if config_class is None:
        from dotenv import load_dotenv

        load_dotenv(override=False)

    app = Flask(__name__)
    if config_class is None and os.environ.get("FLASK_ENV") == "production":
        ProductionConfig.validate()
        config_class = ProductionConfig
    app.config.from_object(config_class or Config)

    if app.config.get("PREFERRED_URL_SCHEME") == "https" or os.environ.get("BEHIND_PROXY") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    _import_models()
    _register_extensions(app)
    _register_security_headers(app)
    _register_blueprints(app)
    _register_core_routes(app)
    _register_cli_commands(app)

    return app


def _import_models():
    """Import all domain models so SQLAlchemy and Alembic register every table."""
    from app.auth import models as _auth_models  # noqa: F401
    from app.evidence import models as _evidence_models  # noqa: F401
    from app.gap_engine import models as _gap_models  # noqa: F401
    from app.integrity import models as _integrity_models  # noqa: F401
    from app.passport import models as _passport_models  # noqa: F401
    from app.recruiter import models as _recruiter_models  # noqa: F401
    from app.scoring import models as _scoring_models  # noqa: F401
    from app.skills import models as _skills_models  # noqa: F401


def _register_extensions(app):
    """Initialize Flask extensions."""
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    init_celery(app)

    @login_manager.user_loader
    def load_user(user_id):
        from app.auth.models import User

        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None


def _register_security_headers(app):
    """Attach baseline HTTP security headers on every response."""

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(self), microphone=(), geolocation=()",
        )
        return response


def _register_blueprints(app):
    """Register all module blueprints."""
    from app.analytics import bp as analytics_bp
    from app.assistant import bp as assistant_bp
    from app.auth import bp as auth_bp
    from app.evidence import bp as evidence_bp
    from app.gap_engine import bp as gap_engine_bp
    from app.integrity import bp as integrity_bp
    from app.leaderboard import bp as leaderboard_bp
    from app.passport import bp as passport_bp
    from app.recruiter import bp as recruiter_bp
    from app.scoring import bp as scoring_bp
    from app.skills import bp as skills_bp

    for blueprint in (
        auth_bp,
        skills_bp,
        evidence_bp,
        integrity_bp,
        scoring_bp,
        gap_engine_bp,
        assistant_bp,
        leaderboard_bp,
        passport_bp,
        recruiter_bp,
        analytics_bp,
    ):
        app.register_blueprint(blueprint)


def _register_core_routes(app):
    """Register root landing and healthcheck routes."""

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.get("/health")
    @limiter.exempt
    def health():
        return jsonify({"status": "ok"}), 200

    @app.get("/limitations")
    def limitations():
        return render_template("limitations.html")


def _register_cli_commands(app):
    """Register Flask CLI commands."""
    import click

    @app.cli.command("init-db")
    def init_db_command():
        """Create database tables directly (useful for local SQLite dev)."""
        db.create_all()
        click.echo("Initialized database tables.")

    @app.cli.command("seed-skills")
    def seed_skills_command():
        """Seed the canonical skill ontology, aliases, and prerequisites."""
        from app.skills.services import seed_skill_ontology

        summary = seed_skill_ontology()
        click.echo(
            f"Seeded ontology: {summary['skills_created']} skills created "
            f"({summary['total_skills']} total), "
            f"{summary['aliases_created']} aliases, "
            f"{summary['prerequisites_created']} prerequisites."
        )

    @app.cli.command("load-jds")
    def load_jds_command():
        """Ingest job descriptions CSV and compute extracted skill mappings."""
        from app.gap_engine.services import run_jd_pipeline

        summary = run_jd_pipeline(use_llm=True)
        click.echo(
            f"JD pipeline: {summary['jobs_created']} new jobs "
            f"({summary['total_jobs']} total), "
            f"{summary['job_skill_links']} skill links "
            f"({summary['low_confidence_links']} low-confidence)."
        )

    @app.cli.command("evaluate-jds")
    def evaluate_jds_command():
        """Evaluate JD skill extraction & mapping against hand-labelled JDs."""
        from app.gap_engine.services import evaluate_extraction_pipeline

        metrics = evaluate_extraction_pipeline(use_llm=False)
        click.echo(
            f"Evaluated {metrics['jds_evaluated']} JDs: "
            f"precision={metrics['precision']:.4f}, "
            f"recall={metrics['recall']:.4f}, "
            f"f1={metrics['f1']:.4f}, "
            f"exact_matches={metrics['exact_match_jds']}"
        )

    @app.cli.command("seed-demo")
    def seed_demo_command():
        """Seed 65 synthetic students, sample college, and demo accounts."""
        from app.auth.demo_seed import seed_synthetic_data

        summary = seed_synthetic_data()
        click.echo(
            f"Demo seed complete: {summary['students_created']} new students "
            f"({summary['total_students']} total), "
            f"{summary['flagged_repos_created']} flagged repos, "
            f"college='{summary['college_name']}' (id={summary['college_id']})."
        )

    @app.cli.command("purge-snapshots")
    def purge_snapshots_command():
        """Delete any temporary proctoring snapshots past the short retention window."""
        from pathlib import Path
        from app.evidence.services import purge_expired_snapshots

        snap_dir = Path(app.instance_path) / "snapshots"
        retention = int(app.config.get("WEBCAM_RETENTION_SECONDS", 300))
        deleted = purge_expired_snapshots(snap_dir, retention_seconds=retention)
        click.echo(f"Purged {deleted} expired snapshot(s) (retention={retention}s).")
