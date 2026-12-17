# SkillProof

A verified skill platform: students prove skills with tests, projects, and code; evidence is integrity-checked; verified skills become deterministic points, ranks, a skill-gap report, and a shareable Skill Passport that recruiters can trust.

> Problem statement EE-02: AI-Based Engineering Employability & Skill-Gap Intelligence

## Golden Rules

1. **No punishment:** A suspicious flag only means "result not accepted" (no points, status unchanged). Students can retry or complete a viva.
2. **Verified skills only** are used for ranking, matching, and passports.
3. **Numbers come from formulas.** The LLM only explains computed results.
4. **The student side never depends on a college.**
5. **Aggregates only** on the college dashboard, hidden below a minimum group size.
6. **Routes handle HTTP only;** all business logic lives in `services.py`.

Full design: see [docs/technical_architecture.md](docs/technical_architecture.md).

## Project Structure

```text
skillproof/
├── app/
│   ├── __init__.py          # create_app()
│   ├── config.py
│   ├── extensions.py        # db, migrate, login_manager, csrf, limiter, celery
│   ├── auth/                # blueprint: __init__.py, routes.py, services.py, models.py
│   ├── skills/
│   ├── evidence/
│   ├── integrity/
│   ├── scoring/
│   ├── gap_engine/
│   ├── assistant/
│   ├── leaderboard/
│   ├── passport/
│   ├── recruiter/
│   ├── analytics/
│   ├── tasks/               # Celery tasks
│   ├── templates/           # base.html, index.html, and per-role folders
│   └── static/              # css, js, img
├── migrations/              # Flask-Migrate / Alembic
├── data/
├── docs/
├── tests/
├── wsgi.py
├── celery_worker.py
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── README.md
```

## Run Instructions

### 1. Configure Environment Variables

Copy `.env.example` to `.env` and fill in any API/OAuth secrets as needed:

```bash
cp .env.example .env
```

On Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

### 2. Run with Docker Compose (Recommended)

Build and start `web` (Gunicorn), `worker` (Celery), `db` (PostgreSQL + pgvector), and `redis`:

```bash
docker compose up --build
```

In a separate terminal, run database migrations and seed the skill ontology:

```bash
docker compose exec web flask db upgrade
docker compose exec web flask seed-skills
```

Verify the running application:
- Home page: `http://localhost:5000/`
- Health check: `http://localhost:5000/health` (returns `{"status": "ok"}`)

### 3. Run Locally with SQLite (No Docker Required)

If `DATABASE_URL` and `REDIS_URL` are left unset (or `DATABASE_URL=sqlite:///skillproof.db`), SkillProof defaults to a local SQLite database (`instance/skillproof.db`) via SQLAlchemy ORM and in-memory rate limiting:

```bash
flask --app wsgi init-db
flask --app wsgi seed-skills
flask --app wsgi run --port 5000
```

If using a virtual environment with all packages from `requirements.txt` (including `Flask-Migrate`):

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
flask --app wsgi db upgrade
flask --app wsgi seed-skills
flask --app wsgi run --port 5000
```

Start the Celery worker in another terminal:

```bash
celery -A celery_worker.celery worker --loglevel=info
```

### 4. Run Tests, Demo & Evaluation

Run unit and route tests (`pytest` when installed, or `unittest` locally):

```bash
pytest
# Or without pytest installed:
python -m unittest tests.test_auth_and_onboarding tests.test_jd_pipeline tests.test_skills_status_flow tests.test_evidence_modules tests.test_integrity_engine tests.test_points_and_leaderboard tests.test_gap_engine_and_assistant tests.test_passport tests.test_recruiter_and_college tests.test_synthetic_and_demo tests.test_formulas_and_routes -v
```

Run the 8-step scripted demo and comprehensive evaluation metrics:

```bash
python scripts/run_demo.py
python scripts/evaluate_all.py
```

Run Playwright E2E browser tests (signup, tab-switch proctoring, passport QR verify):

```bash
pip install -r requirements-dev.txt
playwright install chromium
pytest tests/test_e2e_playwright.py
```

### 5. Production Deployment (Docker + Gunicorn + Nginx / Render / Railway)

Set strong secrets (`SECRET_KEY`, `PASSPORT_SIGNING_KEY`), `FLASK_ENV=production`, managed `DATABASE_URL` (PostgreSQL + pgvector), and `REDIS_URL` in `.env`, then launch the production stack behind Nginx:

```bash
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml exec web flask db upgrade
docker compose -f docker-compose.prod.yml exec web flask seed-skills
docker compose -f docker-compose.prod.yml exec web flask load-jds
```

- **Render:** Use [render.yaml](render.yaml) (Docker Gunicorn web service + Celery worker + managed Postgres & Redis).
- **Snapshot retention cleanup:** Schedule `flask --app wsgi purge-snapshots` periodically (defaults to 300s retention via `WEBCAM_RETENTION_SECONDS`).
- **Limitations & Privacy page:** Available at `/limitations` (linked in the footer).
