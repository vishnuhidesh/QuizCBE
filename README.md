# Offenso QuizPulse — Production-Ready Real-Time Competitive Quiz Platform

A high-concurrency, real-time competitive quiz platform engineered with **Django 5.2 LTS**, **Django Channels**, **Redis**, **PostgreSQL**, **Celery**, **Nginx**, **Tailwind CSS**, **HTMX**, **Alpine.js**, and **Chart.js**. Designed and load-tested to support **500+ simultaneous live participants** with server-authoritative timers, idempotent ACID scoring, and real-time leaderboards.

---

## Architecture Overview

| Service | Technology | Role |
|---|---|---|
| **Reverse Proxy** | Nginx 1.27 | Routes `/` to Gunicorn, `/ws/` to Uvicorn ASGI, serves `/static/` and `/media/` |
| **Web (HTTP)** | Gunicorn + Django 5.2 LTS | Auth, RBAC dashboards, quiz/question CRUD, analytics, CSV/Excel/PDF exports |
| **ASGI (WebSockets)** | Uvicorn + Django Channels | Persistent WebSocket connections (`/ws/.../live/`, `/ws/.../host/`), clock sync, live events |
| **Database** | PostgreSQL 16 | Normalized schema, persistent connection pooling, atomic transactions, indexed leaderboards |
| **Cache & Broker** | Redis 7 | Channel layer pub/sub, cached sanitized question payloads, live online counts, rate limiting |
| **Async Workers** | Celery Worker + Beat | Auto-advance question timers, upcoming quiz reminder notifications, async tasks |

### Django Applications
- `core`: Audit logging, global `PlatformSettings`, RBAC decorators/mixins, healthcheck (`/health/`), `seed_demo` & `prepare_load_test` commands
- `accounts`: Custom email-based `User` model (`SUPER_ADMIN`, `HOST`, `PARTICIPANT`), registration with all mandatory fields, email verification, password reset, user directory & CSV/XLSX export
- `quizzes`: `QuizCategory`, `Quiz`, `QuizHost`, `QuizRegistration`, join-code routing, capacity & window enforcement
- `questions`: 7 question types (`SINGLE_MCQ`, `MULTI_MCQ`, `TRUE_FALSE`, `IMAGE_BASED`, `TEXT_BASED`, `FILL_BLANK`, `NUMERICAL`), reusable Question Bank, CSV & Excel bulk import
- `live_sessions`: `QuizSession`, `SessionParticipant`, `QuizAttempt`, `ParticipantAnswer`, `SessionConnectionEvent`, `LiveQuizConsumer`, `HostControlConsumer`, Redis state manager
- `leaderboard`: Real-time & finalized tie-broken rankings, top-3 podium, Global Hall of Fame
- `analytics`: Admin Analytics Studio (Chart.js), session/question reports, participant reports, CSV / Excel / PDF exports
- `notifications`: In-app & email notifications for registrations, upcoming/live quizzes, and results
- `participants`: Personalized participant dashboard, performance trends, and quiz history

---

## Quick Start (Fresh Machine)

No local Python, PostgreSQL, or Redis installation is required—only **Docker** and **Docker Compose**.

### Windows (One-Click)
Double-click or run:
```bat
run.bat
```

### Cross-Platform (Linux / macOS / Windows CLI)
```bash
cp .env.example .env
# Edit .env to set strong DJANGO_SECRET_KEY and POSTGRES_PASSWORD
docker compose up -d --build
```

The startup entrypoint automatically waits for PostgreSQL, runs `migrate`, and collects static assets. Demo data is **not** seeded automatically on startup—run it manually only when needed:

```bash
# Demo accounts + both Cybersecurity quizzes
docker compose exec web python manage.py seed_demo

# Only the two Cybersecurity quizzes (no demo accounts)
docker compose exec web python manage.py seed_cybersecurity_quiz
```

- **Application URL:** http://localhost
- **Health Check:** http://localhost/health/
- **Admin Analytics Studio:** http://localhost/analytics/admin/

---

## Default Seeded Accounts (Local Development)

> Change these credentials in `.env` before deploying to a public environment.

| Role | Email | Password |
|---|---|---|
| **Super Administrator** | `admin@quizpulse.local` | `ChangeMeAdmin!2026` |
| **Quiz Administrator / Host** | `host@quizpulse.local` | `ChangeMeHost!2026` |
| **Demo Participant** | `alex@quizpulse.local` | `ChangeMeUser!2026` |

Pre-seeded live-ready quiz join code: **`CYBER30`** (`Cybersecurity Challenge`, 30 questions)

---

## Administrator & Host Usage Guide

1. **Create a Quiz:** Sign in as Host or Super Admin -> **Manage Quizzes** -> **+ Create New Quiz**. Configure visibility, join code, duration, randomization, negative marking, speed bonus, and result publication mode.
2. **Add Questions / Bulk Import:** Open the quiz management page to add any of the 7 supported question types, pull questions from the **Question Bank**, or upload a `.csv` / `.xlsx` file (downloadable template provided on the page).
3. **Launch a Live Session:** Click **Launch Live Session** on the quiz page (optionally enabling **Auto-advance**) to open the **Host Console**.
4. **Control the Live Event:**
   - Participants join via `/quizzes/join-code/` using either the quiz join code or the session code and wait in the Waiting Room.
   - Click **Start Live Quiz (Q1)** to broadcast Question 1 and start the server-authoritative countdown across all clients.
   - Use **Pause / Resume**, **+15s Extend**, **Reveal Answer**, **Next Question**, **Skip**, **Kick Participant**, **End Quiz**, or **Reset Session** in real time.
5. **Reports & Exports:** Open **Admin Analytics** or any session's **Report** page to inspect question-wise accuracy, option distributions, and export results as **CSV**, **Excel (.xlsx)**, or **PDF**.

---

## Database Backup & Restore

### Backup PostgreSQL
```bash
docker compose exec -T db pg_dump -U quiz_user quiz_platform > backup_$(date +%Y%m%d_%H%M%S).sql
```

### Restore PostgreSQL
```bash
cat backup_file.sql | docker compose exec -T db psql -U quiz_user -d quiz_platform
```

---

## Development Mode (Hot Reload)

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
```

---

## Automated Tests

Run the full `pytest` suite (authentication, RBAC, question evaluation, CSV bulk import, scoring/tie-breaking, expiration/duplicate rejection, WebSocket handshake & reconnection, and CSV/XLSX/PDF exports) inside Docker against PostgreSQL and Redis:

```bash
docker compose exec -T -e DJANGO_SETTINGS_MODULE=config.settings.dev web pytest -v
```

Latest verified test run: **9/9 tests passed**.

---

## Load Testing (200 / 300 / 500 Concurrent Participants)

The Locust suite in [load_tests/locustfile.py](file:///c:/Users/vishn/OneDrive/Desktop/Quiz%20CBE/load_tests/locustfile.py) simulates full end-to-end participant journeys (CSRF login, live session join, persistent WebSocket connection, `state_sync` handling, live WebSocket answer submission with ACK verification, and dashboard/leaderboard browsing).

### Running Load Tests
1. Seed 500 benchmark accounts and an active benchmark session:
   ```bash
   docker compose exec -T web python manage.py prepare_load_test --users 500
   ```
2. Temporarily set `RATE_LIMIT_ENABLED=False` in `.env` during single-IP synthetic testing (restore `True` afterward), then run Locust:
   ```bash
   docker compose exec -T -e LOAD_TEST_SESSION_ID=<SESSION_UUID> web \
     locust -f load_tests/locustfile.py --host=http://nginx --users 500 --spawn-rate 30 --run-time 45s --headless --only-summary
   ```

### Verified Load Test Results (Docker Compose on Local Host)

| Concurrent Users | Total Requests | Error Rate | `ws_connect` Median / p95 | `ws_submit_answer_ack` Median / p95 | `/dashboard/` Median | `/leaderboard/session/` Median |
|---|---|---|---|---|---|---|
| **200 users** (30s) | 2,334 | **0.00%** | 40 ms / 120 ms | 26 ms / 89 ms | 41 ms | 29 ms |
| **300 users** (35s) | 3,103 | **0.00%** | 34 ms / 170 ms | 27 ms / 120 ms | 68 ms | 59 ms |
| **500 users** (45s) | 3,475 | **0.00%** | 29 ms / 91 ms | 23 ms / 65 ms | 76 ms | 69 ms |

Peak container telemetry captured during the **500-user** run:
- `asgi` (Uvicorn 2 workers): **37.90% CPU**, **207.7 MiB RAM**
- `redis`: **5.88% CPU**, **10.72 MiB RAM**
- `nginx`: **10.27% CPU**, **40 MiB RAM**
- `db` (PostgreSQL 16): **82.19% CPU**, **72.29 MiB RAM**
- `web` (Gunicorn 4 workers + Locust runner): **426.27% CPU**, **436.5 MiB RAM**

> Note: Initial `POST /accounts/login` bursts reflect intentional PBKDF2 password hashing CPU cost across 4 Gunicorn workers; once authenticated, live WebSocket connections and answer submissions sustain sub-30ms median latency at 500 concurrent users with 0% errors.
