# SkillProof

A verified skill platform: students prove skills with tests, projects and code; the proof is integrity-checked; verified skills become points, ranks, a skill-gap report and a shareable Skill Passport that recruiters can trust.

> Problem statement EE-02: AI-Based Engineering Employability & Skill-Gap Intelligence

## Golden Rules (never break these)

1. **No punishment.** A suspicious flag only means "result not accepted" (no points, status unchanged). Student can retry or re-verify.
2. **Verified skills only** are used for ranking and matching.
3. **Numbers come from formulas.** The LLM only explains them.
4. **Student side never depends on a college.**
5. **Aggregates only** on the college dashboard, hidden below a minimum group size.

## Tech Stack

| Layer | Tool |
|---|---|
| Web framework | Flask (app factory + blueprints) |
| Templates | Jinja2, Tailwind CSS, Chart.js (optional HTMX / Alpine.js) |
| ORM / migrations | SQLAlchemy + Flask-Migrate (Alembic) |
| Database | SQLite via SQLAlchemy ORM (local/prototype); PostgreSQL + pgvector (Docker/prod) |
| Auth | Flask-Login (sessions), Flask-WTF (CSRF), roles: `student`, `recruiter`, `college_admin` |
| Queue / cache | Redis + Celery (leaderboards use Redis sorted sets) |
| Storage | S3-compatible or Supabase Storage |
| AI / NLP | LLM API (JD extraction, viva questions, explanations), `sentence-transformers` |
| Verification | GitHub REST API, code fingerprinting (winnowing/MOSS-style), commit rules |
| Proctoring | `visibilitychange` API + MediaPipe / face-api.js (in `static/js`, with consent) |
| Passport | Signed token (`itsdangerous`), `qrcode`, public `/verify/<token>` page, WeasyPrint PDF |
| Server | Gunicorn (+ Nginx in prod), Docker Compose |

Full design: see `docs/technical_architecture.md`.

## Project Structure

```
skillproof/
├── app/
│   ├── __init__.py        # create_app()
│   ├── config.py  extensions.py
│   ├── auth/  skills/  evidence/  integrity/  scoring/
│   ├── gap_engine/  assistant/  leaderboard/  passport/
│   ├── recruiter/  analytics/        # each: routes.py, services.py, models.py
│   ├── tasks/             # Celery tasks
│   ├── templates/         # base.html + per-role folders
│   └── static/            # css, js, img
├── migrations/
├── data/                  # job descriptions, seed ontology, synthetic students
├── docs/                  # Report 1, technical_architecture.md
├── tests/
├── wsgi.py  celery_worker.py
├── requirements.txt  Dockerfile  docker-compose.yml
├── .env.example
└── README.md
```

Rule: routes handle HTTP and rendering only. All logic lives in `services.py`.

## Build Steps

### Step 1: Setup
- Flask app factory with one blueprint per module, Jinja `base.html`, Tailwind.
- `docker-compose.yml` with Postgres (pgvector), Redis, web, worker.
- Add project rules (stack + Golden Rules) so AI agents follow them.

**Before prompting Antigravity**
1. Create an empty folder `skillproof` and open it as the workspace.
2. Create `/docs` and put the Report 1 PDF and `technical_architecture.md` inside.
3. Put this `README.md` in the root.
4. Switch the agent to **Planning mode**.

**Antigravity prompt (Step 1)**

```
Read /docs/SkillProof_Report1_Idea_Overview.pdf, /docs/technical_architecture.md and /README.md.
Follow technical_architecture.md as the source of truth.

Task (Step 1 only, do not build any features yet):

1. Create a Flask project using the app factory pattern (create_app in app/__init__.py)
   with the folder structure from technical_architecture.md section 4.
2. Create one blueprint per module under app/: auth, skills, evidence, integrity,
   scoring, gap_engine, assistant, leaderboard, passport, recruiter, analytics
   (each with __init__.py, routes.py, services.py, models.py; register all in the factory).
3. Add extensions.py (SQLAlchemy, Flask-Migrate, Flask-Login, Flask-WTF CSRF,
   Flask-Limiter, Celery) and config.py reading from environment variables.
4. Templates: base.html (Tailwind via CDN for now, navbar, flash messages) and a
   simple home page at "/" using Jinja inheritance.
5. Add GET /health returning JSON {"status": "ok"}.
6. Add celery_worker.py, wsgi.py, requirements.txt and a Dockerfile.
7. docker-compose.yml with services: web (Gunicorn), worker (Celery),
   Postgres with pgvector, Redis.
8. .env.example with: DATABASE_URL, REDIS_URL, SECRET_KEY,
   PASSPORT_SIGNING_KEY, GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET,
   LLM_API_KEY, STORAGE_BUCKET.
9. Create a project rules file in .agent/rules/ containing:
   - No punishment: a suspicious flag only means "result not accepted".
   - Rankings and matching use verified skills only.
   - Numbers come from formulas; the LLM only explains them.
   - The student side never depends on a college.
   - College dashboard shows aggregates only, hidden below a minimum group size.
   - Routes handle HTTP only; logic goes in services.py.
10. Update README.md with run instructions.

Produce an implementation plan first and wait for my approval before writing code.
```

**Check when done**
- Local SQLite run (`flask --app wsgi init-db` and `flask --app wsgi run --port 5000`) or `docker compose up --build` starts without errors.
- `http://localhost:5000` shows the home page.
- `http://localhost:5000/health` returns `{"status": "ok"}`.
- `flask db upgrade` (Docker/Postgres) or `flask --app wsgi init-db` (SQLite ORM) runs without errors.

Step 1 is complete only when all four checks pass.

### Step 2: Database and Skill Ontology
- Tables (via SQLAlchemy ORM in SQLite locally, or Alembic + PostgreSQL/pgvector in Docker): `users`, `colleges`, `student_profiles`, `skills`, `skill_prerequisites`, `skill_aliases`, `user_skills`, `evidence`, `integrity_flags`, `points_ledger`, `jobs`, `job_skills`, `passports`, `contact_requests`.
- `user_skills.status`: `unverified | tested | evidence_backed | fully_verified`.
- Seed 40-60 skills with prerequisites (Docker needs Linux, ML needs Python + Statistics) via `flask --app wsgi seed-skills`.

### Step 3: Auth and Onboarding
- Signup: **College student** or **Independent learner**.
- Optional college linking (shown as "not verified by college" if the college hasn't joined).
- Independent learners set a self-declared location (low trust, city/state level only).
- Role decorators protecting student, recruiter and college routes.

### Step 4: Job Description Pipeline
- Collect 100-200 job descriptions.
- LLM extracts skills as structured JSON, then map to ontology IDs (embeddings + aliases). Mark low-confidence items.
- Compute demand per skill (e.g. "60% of Data Analyst jobs need SQL").
- Hand-label 50-100 JDs and write a precision/recall script.

### Step 5: Student Profile and Status Flow
- Add skills (start as Unverified) with a status timeline page.
- State machine in `skills/services.py`: Unverified → Tested → Evidence-backed → Fully verified.

### Step 6: Evidence Modules
- **Assessments:** MCQ + coding tasks, timed page, tab-change warning then skip, optional webcam face-count (JS in `static/js`).
- **GitHub:** OAuth, repo picker, commit analyzer (count, time spread, largest commit), ownership check.
- **Certificates / manual projects:** upload, metadata extraction, skill matching.

### Step 7: Integrity Engine
- Code similarity against other students and a reference set (Celery task).
- AI-use indicators reported as a confidence level, never a verdict.
- Viva generator: LLM reads the student's own repo and asks 3 questions; answers are scored.
- High confidence means **not accepted** (no points, no status change), with evidence and a retry option.

### Step 8: Points and Leaderboard
- `points = base × difficulty × integrity_factor × recency_decay`
- Same repo earns points once; per-category caps.
- Log every award in `points_ledger`.
- Redis sorted sets per skill, domain and location. Opt-in, optional username, minimum group size.

### Step 9: Skill-Gap Engine and AI Assistant
- Gap = demand × (1 − verified level); role-fit = 1 − Σgap / Σdemand.
- Topological sort on prerequisites for learning order.
- Output: role-fit %, ranked gaps with reasons, suggested project per gap.
- Assistant gets the computed JSON and may only explain it.

### Step 10: Skill Passport
- Job-specific report: skills, evidence, integrity status, match score, gaps. Student can hide items.
- Signed token, QR code, public `/verify/<token>` page showing live data, PDF export.

### Step 11: Recruiter and College Dashboards
- **Recruiter:** paste requirement, parse to skills (reuse Step 4), rank verified students with reasons, send contact request. Details shared only after the student accepts. No name, gender or college in ranking.
- **College:** aggregate charts (Chart.js) only for linked students, hidden below threshold.

### Step 12: Synthetic Data and Demo
- Generate 50-100 synthetic students (genuine, copied, AI-made repos, one independent learner) and one sample college.
- Script the 8 demo steps from Report 1, section 12.

### Step 13: Testing and Evaluation
- `pytest` for formulas (same input, same output) and routes.
- Playwright run of key flows: signup, test with tab switch, passport QR scan.
- Metrics: extraction accuracy, matching accuracy, flag precision/recall, before/after role-fit, recruiter ranking agreement.

### Step 14: Security, Privacy and Deploy
- Consent screens, short webcam retention, rate limits, input validation, signed URLs.
- Deploy with Docker on Render/Railway/VPS (Gunicorn + Nginx), managed Postgres and Redis.
- Add a Limitations page (Report 1, section 11).

## Recommended Build Order

`1 → 2 → 3 → 4 → 5 → 8 → 9` (early end-to-end gap report) `→ 6 → 7 → 10 → 11 → 12 → 13 → 14`

## Quick Start

### Local (SQLite via SQLAlchemy ORM)
```bash
flask --app wsgi init-db
flask --app wsgi seed-skills
flask --app wsgi run --port 5000
# App:    http://localhost:5000
# Health: http://localhost:5000/health
```

### Docker Compose (PostgreSQL + pgvector + Redis)
```bash
git clone <repo-url> && cd skillproof
cp .env.example .env        # add DB, Redis, GitHub OAuth, LLM API keys
docker compose up --build
docker compose exec web flask db upgrade
docker compose exec web flask seed-skills
# App:    http://localhost:5000
# Health: http://localhost:5000/health
```

## Environment Variables

```
DATABASE_URL=
REDIS_URL=
SECRET_KEY=
PASSPORT_SIGNING_KEY=
GITHUB_CLIENT_ID=
GITHUB_CLIENT_SECRET=
LLM_API_KEY=
STORAGE_BUCKET=
```

## Limitations

Prototype uses synthetic data. AI/plagiarism detectors can be wrong, so flags never penalize. Proctoring reduces but cannot eliminate cheating. Location for independent learners is self-declared. See `/docs` for details.
