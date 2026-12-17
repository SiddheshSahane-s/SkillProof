# SkillProof: Technical Architecture (Flask + Jinja)

Relative path in repo: `docs/technical_architecture.md`

Companion to Report 1 (idea) and `README.md` (build steps). Agents should treat this file as the source of truth for design decisions.

---

## 1. Design Principles

1. **No punishment.** Integrity flags mean "result not accepted": no points, status unchanged, retry allowed.
2. **Verified skills only** feed rankings, matching and passports.
3. **Formulas compute, LLM explains.** Scores, gaps and ranks are deterministic.
4. **Student side is college-independent.** Colleges are an optional add-on.
5. **Privacy by default.** Opt-in webcam and leaderboard, aggregate-only college data, consent before recruiter contact.

---

## 2. System Overview

One Flask application serves HTML pages (Jinja2) and a small JSON API used by page scripts (test timer, tab-change events, webcam checks).

```
                +--------------------------------------+
                |  Browser                             |
                |  Jinja pages + Tailwind + Chart.js   |
                |  small JS: proctoring, test timer    |
                +-------------------+------------------+
                                    | HTTPS (session cookie + CSRF)
                +-------------------v------------------+
                |        Flask app (Gunicorn)          |
                |  Blueprints:                         |
                |  auth  skills  evidence  integrity   |
                |  scoring  gap_engine  assistant      |
                |  leaderboard  passport  recruiter    |
                |  analytics                           |
                +----+------------+-------------+------+
                     |            |             |
          +----------v--+   +-----v----+   +----v---------+
          | PostgreSQL  |   |  Redis   |   | Object       |
          | + pgvector  |   | cache,   |   | storage      |
          |             |   | queue,   |   | (certs,      |
          |             |   | boards   |   | snapshots)   |
          +-------------+   +-----+----+   +--------------+
                                  |
                      +-----------v-----------+
                      |    Celery workers     |
                      | repo analysis,        |
                      | plagiarism, JD        |
                      | extraction, embeddings|
                      +-----------+-----------+
                                  |
          +-----------------------+---------------------+
          |                       |                     |
    GitHub REST API          LLM API          sentence-transformers
```

---

## 3. Tech Stack

| Layer | Choice |
|---|---|
| Web framework | Flask (app factory + blueprints) |
| Templates | Jinja2, Tailwind CSS, Chart.js, optional HTMX or Alpine.js for small interactions |
| ORM and migrations | SQLAlchemy (Flask-SQLAlchemy) + Flask-Migrate (Alembic) |
| Database | SQLite via SQLAlchemy ORM (local/prototype); PostgreSQL + pgvector (Docker/prod) |
| Auth | Flask-Login (session cookies), role decorators: student, recruiter, college_admin |
| Forms and CSRF | Flask-WTF |
| Queue / cache / boards | Redis + Celery |
| Rate limiting | Flask-Limiter |
| Storage | S3-compatible or Supabase Storage |
| NLP | LLM API (structured JSON output), sentence-transformers |
| Verification | GitHub REST API, winnowing fingerprints, commit rules |
| Proctoring | Browser `visibilitychange`, MediaPipe / face-api.js in static JS |
| Passport | HMAC-signed token (`itsdangerous`), `qrcode`, public verify page |
| PDF export | WeasyPrint (renders a Jinja template to PDF) |
| Server | Gunicorn behind Nginx (prod), Docker Compose (dev) |
| Tests | pytest, Playwright for browser flows |

---

## 4. Project Structure

```
skillproof/
├── app/
│   ├── __init__.py          # app factory create_app()
│   ├── config.py
│   ├── extensions.py        # db, migrate, login_manager, csrf, limiter, celery
│   ├── auth/                # each module is a blueprint:
│   ├── skills/              #   __init__.py, routes.py, services.py, models.py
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
│   ├── templates/
│   │   ├── base.html
│   │   ├── auth/  student/  recruiter/  college/  passport/
│   └── static/
│       ├── css/  js/  img/
├── migrations/
├── data/                    # job descriptions, seed ontology, synthetic students
├── docs/                    # Report 1, this file
├── tests/
├── wsgi.py
├── celery_worker.py
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── README.md
```

---

## 5. Modules (Blueprints)

| Module | Responsibility |
|---|---|
| `auth` | Signup, login, roles, college linking, independent learner flag |
| `skills` | Ontology (skills, prerequisites, aliases), skill status state machine |
| `evidence` | GitHub, assessments, certificates, manual projects |
| `integrity` | Plagiarism, commit analysis, AI-use indicators, proctoring flags, viva |
| `scoring` | Points formula, caps, recency decay, ledger |
| `gap_engine` | Job vs verified skills, importance ranking, prerequisite ordering |
| `assistant` | LLM explanations of computed results only |
| `leaderboard` | Per-skill, per-domain, per-location rankings with thresholds |
| `passport` | Job-specific report, signed token, QR, verify page |
| `recruiter` | Requirement parsing, reverse matching, contact requests |
| `analytics` | College aggregates with hide-below-threshold rule |

Rule: routes only handle HTTP and rendering. All logic lives in `services.py` so it can be unit tested and reused by Celery tasks.

---

## 6. Data Model

| Table | Key columns |
|---|---|
| `users` | id, email, password_hash, role, created_at |
| `colleges` | id, name, joined (bool), min_group_size |
| `student_profiles` | user_id, account_type (college / independent), college_id (nullable), location, location_source (verified / self_declared), leaderboard_opt_in, username |
| `skills` | id, name, domain, embedding (vector) |
| `skill_aliases` | skill_id, alias |
| `skill_prerequisites` | skill_id, prerequisite_id |
| `user_skills` | user_id, skill_id, status (unverified / tested / evidence_backed / fully_verified), updated_at |
| `evidence` | id, user_id, skill_id, type (github / assessment / certificate / project), payload (JSONB), accepted (bool) |
| `integrity_flags` | id, evidence_id, check_type, confidence, details (JSONB) |
| `points_ledger` | id, user_id, skill_id, evidence_id, points, factors (JSONB), created_at |
| `jobs` | id, title, source, raw_text, domain |
| `job_skills` | job_id, skill_id, confidence |
| `passports` | id, user_id, job_ref, token, hidden_items (JSONB), created_at |
| `contact_requests` | id, recruiter_id, student_id, status (pending / accepted / declined) |

Never delete from `points_ledger`; corrections are new rows so scores stay reproducible. `JSONB` and `vector` columns use portable SQLAlchemy ORM types (`JSON` on SQLite, native `JSONB`/`pgvector` on PostgreSQL).

---

## 7. Core Flows

### 7.1 Skill verification state machine

```
Unverified --(passed assessment)--> Tested
Tested --(accepted repo/project + passed viva)--> Evidence-backed
Evidence-backed --(multiple independent sources)--> Fully verified
```

A transition happens only if the evidence is `accepted = true`. Flagged evidence leaves the status unchanged.

### 7.2 Job description pipeline

1. Load JDs (CSV or dataset) into `jobs`.
2. LLM extracts skills as structured JSON.
3. Map each term to a skill ID: alias match first, then embedding similarity. Below a threshold, mark low-confidence.
4. Demand: `demand(skill, role) = jobs_with_skill / jobs_for_role`.
5. Evaluate against 50-100 hand-labelled JDs (precision, recall).

### 7.3 Integrity pipeline (async via Celery)

```
Evidence submitted -> Celery task
  -> similarity check (fingerprints vs other students + reference set)
  -> commit analysis (count, spread, largest commit share)
  -> style-uniformity / AI-use indicator
  -> combine into confidence
  -> confidence high?  yes: accepted=false, flag stored, show retry/viva
                       no:  accepted=true
```

The page polls a status endpoint (or uses HTMX polling) until the task finishes. Viva: the LLM reads the student's repo files and generates 3 questions; scored answers can flip a rejected result to accepted.

### 7.4 Gap engine

```
for each required skill s of the target role:
    gap(s) = demand(s) * (1 - level(s))      # level = verified level, 0 if none
role_fit = 1 - sum(gap) / sum(demand)
order gaps by gap desc, then topological sort by prerequisites
```

Output JSON: role_fit, ranked gaps with reason and evidence, suggested project per gap. The assistant receives this JSON and only explains it.

### 7.5 Passport verification

1. Build passport data, store it, create `token = signed(passport_id)` with `itsdangerous`.
2. QR encodes `https://<host>/verify/<token>`.
3. The verify page renders live data from the database, so an edited PDF fails to match.
4. Student controls visibility via `hidden_items`.

### 7.6 Recruiter matching

Same engine as the gap report, reversed (one job against many students). Rank by verified skills only, with no name, gender or college input. Contact details stay hidden until `contact_requests.status = accepted`.

---

## 8. Scoring Formulas

```
points = base * difficulty * integrity_factor * recency_decay

recency_decay    = 0.5 ^ (age_in_days / half_life_days)
integrity_factor = 0 if not accepted else 1
```

- A repo earns points once.
- Per-category caps (assessments, repos, certificates, projects).
- Difficulty multipliers: easy 1.0, medium 1.5, hard 2.0 (tunable).
- Every award is written to `points_ledger` with the factors used.

---

## 9. Leaderboard

- Redis sorted sets: `lb:{scope}:{skill|domain|overall}:{location_key}`
- Scopes: area, city, district, state, country, global.
- Shown only if the student opted in and the group meets the minimum size.
- Independent learners' locations are self-declared and used at city/state level only.

---

## 10. Routes

### Pages (Jinja, HTML)

| Route | Purpose |
|---|---|
| `/` | Landing |
| `/login`, `/signup` | Auth (student type choice) |
| `/student/dashboard` | Verified skills, role-fit, gaps, points, rank |
| `/student/skills` | Add and verify skills |
| `/student/test/<id>` | Proctored assessment |
| `/student/passport` | Create and share passports |
| `/recruiter/search` | Requirement input, ranked results |
| `/college/dashboard` | Aggregate analytics |
| `/verify/<token>` | Public passport verification |

### JSON API (called by page scripts), prefix `/api`

| Area | Endpoints |
|---|---|
| System | `GET /health` |
| Assessments | `POST /api/assessments/<id>/event` (tab-change, face-count), `POST /api/assessments/<id>/submit` |
| Evidence | `POST /api/evidence/github`, `POST /api/evidence/certificate`, `POST /api/evidence/project` |
| Integrity | `GET /api/me/flags`, `GET /api/tasks/<id>/status`, `POST /api/viva/<evidence_id>/answer` |
| Gap | `GET /api/me/gap?role=...` |
| Assistant | `POST /api/assistant/explain` |
| Leaderboard | `GET /api/leaderboard?scope=...&skill=...` |
| Recruiter | `POST /api/recruiter/search`, `POST /api/recruiter/contact` |
| Student inbox | `POST /api/me/contact-requests/<id>/respond` |

---

## 11. Security and Privacy

- Password hashing (argon2/bcrypt), secure session cookies (HttpOnly, SameSite), CSRF on all forms and AJAX calls.
- Role decorators (`@role_required("student")`) on every protected route.
- Jinja autoescaping stays on; never mark user content as `|safe`.
- Consent screens for webcam and leaderboard; snapshots auto-deleted after a short retention.
- Rate limiting, input validation, signed upload URLs, file type and size checks.
- Recruiters see no contact details before acceptance.
- College analytics: aggregates only, hidden below the minimum group size.
- Secrets only in environment variables.

---

## 12. Deployment

| Component | Local (SQLite) | Dev (Docker) | Production |
|---|---|---|---|
| Web | Flask dev server / Gunicorn | docker-compose (Gunicorn) | Render / Railway / VPS (Docker) + Nginx |
| Background tasks | Sync fallback / local | docker-compose (Celery) | Same host or separate service |
| Database | SQLite (`sqlite:///skillproof.db` via SQLAlchemy ORM) | docker-compose (Postgres + pgvector) | Managed Postgres |
| Queue / cache | In-memory fallback | docker-compose (Redis) | Managed Redis |

---

## 13. Evaluation Plan

| Metric | Method |
|---|---|
| Skill extraction accuracy | Precision/recall on 50-100 hand-labelled JDs |
| Skill matching accuracy | Correct ontology mapping rate |
| Gap report quality | Agreement with teacher/senior judgment |
| Improvement | Role-fit before vs after a recommended project |
| Integrity checks | Caught vs wrongly flagged on genuine, copied and AI-made repos |
| Recruiter ranking | Match with human pick |

---

## 14. Limitations

Prototype uses synthetic data. AI-use and plagiarism detectors can be wrong, so flags never penalize. Proctoring reduces but cannot remove cheating. Self-declared locations are low trust. Real student behavior may differ from the demo.
