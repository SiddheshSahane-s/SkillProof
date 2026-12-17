---
trigger: always_on
description: SkillProof Golden Rules, architecture conventions, and tech stack boundaries.
---

# SkillProof Project Rules

Follow `docs/technical_architecture.md` as the source of truth for system design.

## Golden Rules (Never Break These)

1. **No punishment:** A suspicious flag only means "result not accepted" (no points awarded, skill status unchanged, retry or viva allowed).
2. **Verified skills only:** Rankings, recruiter matching, and Skill Passports use verified skills only.
3. **Formulas compute; LLM explains:** Numbers (scores, gaps, ranks) come from deterministic formulas in code; the LLM only explains computed JSON results.
4. **Student independence:** The student side never depends on a college. Colleges are strictly an optional add-on.
5. **Aggregate-only college analytics:** The college dashboard shows aggregates only and hides metrics below a minimum group size.
6. **Thin routes, fat services:** Routes (`routes.py`) handle HTTP, validation, and rendering only; all business logic lives in `services.py` so it can be unit tested and reused by Celery tasks.

## Stack & Conventions

- **Framework:** Flask app factory (`app/__init__.py:create_app`) with one blueprint per domain module (`auth`, `skills`, `evidence`, `integrity`, `scoring`, `gap_engine`, `assistant`, `leaderboard`, `passport`, `recruiter`, `analytics`).
- **Database & Migrations:** SQLAlchemy (`Flask-SQLAlchemy`) ORM with SQLite (`sqlite:///skillproof.db`) for local development/prototype and PostgreSQL + pgvector with Alembic (`Flask-Migrate`) for Docker/production. Never delete rows from `points_ledger`.
- **Queue & Boards:** Redis + Celery (`app/tasks/`).
- **Security:** Flask-Login session cookies (`HttpOnly`, `SameSite=Lax`), Flask-WTF CSRF protection, Flask-Limiter rate limiting, Jinja autoescaping enabled (never mark user input `|safe`), and secrets loaded only from environment variables.
