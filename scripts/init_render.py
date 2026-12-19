"""Idempotent database initialization and seeding helper for Render/Docker startups."""

import logging

from sqlalchemy import inspect, text

logger = logging.getLogger(__name__)


def _ensure_postgres_pgvector(db) -> None:
    if db.engine.dialect.name != "postgresql":
        return
    try:
        with db.engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    except Exception as exc:
        logger.warning("Could not create pgvector extension (may already exist or lack privilege): %s", exc)


def _ensure_missing_columns(db) -> None:
    """Safely add columns introduced after 0001_initial_schema if upgrading an existing DB."""
    inspector = inspect(db.engine)
    tables = set(inspector.get_table_names())

    if "users" in tables:
        user_cols = {c["name"] for c in inspector.get_columns("users")}
        if "college_id" not in user_cols:
            with db.engine.begin() as conn:
                conn.execute(text("ALTER TABLE users ADD COLUMN college_id INTEGER"))
                logger.info("Added missing column users.college_id")

    if "student_profiles" in tables:
        sp_cols = {c["name"] for c in inspector.get_columns("student_profiles")}
        additions = [
            ("full_name", "VARCHAR(120)"),
            ("avatar_filename", "VARCHAR(255)"),
            ("bio", "TEXT"),
            ("state", "VARCHAR(80) NOT NULL DEFAULT 'Maharashtra'"),
            ("district", "VARCHAR(80) NOT NULL DEFAULT 'Pune'"),
            ("area", "VARCHAR(120)"),
            ("github_username", "VARCHAR(120)"),
            ("linkedin_url", "VARCHAR(255)"),
        ]
        for col_name, col_ddl in additions:
            if col_name not in sp_cols:
                with db.engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE student_profiles ADD COLUMN {col_name} {col_ddl}"))
                    logger.info("Added missing column student_profiles.%s", col_name)


def init_database_and_seed(app) -> None:
    """Ensure tables, columns, and initial ontology/demo data exist on fresh deploys."""
    from app.auth.demo_seed import seed_synthetic_data
    from app.auth.models import User
    from app.extensions import db
    from app.gap_engine.models import Job
    from app.gap_engine.services import run_jd_pipeline
    from app.skills.models import Skill
    from app.skills.services import seed_skill_ontology

    with app.app_context():
        _ensure_postgres_pgvector(db)
        db.create_all()
        _ensure_missing_columns(db)

        if Skill.query.count() == 0:
            logger.info("Seeding skill ontology...")
            seed_skill_ontology()
        if Job.query.count() == 0:
            logger.info("Seeding job descriptions...")
            run_jd_pipeline(use_llm=False)
        if User.query.count() == 0:
            logger.info("Seeding demo and simulated accounts...")
            seed_synthetic_data()


if __name__ == "__main__":
    import sys
    from pathlib import Path

    project_root = str(Path(__file__).resolve().parents[1])
    if project_root not in sys.path:
        sys.path.insert(0, project_root)

    logging.basicConfig(level=logging.INFO)
    from wsgi import app as flask_app

    init_database_and_seed(flask_app)
    print("Render database initialization complete.")
