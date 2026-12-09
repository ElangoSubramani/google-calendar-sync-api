# Google Calendar Two-Way Sync API

A FastAPI backend that manages calendar events and keeps **Google Calendar** and **PostgreSQL** in automatic two-way sync.

| Direction | How |
|---|---|
| REST API → Google Calendar + PostgreSQL | Every create, update or delete is written to both, in one DB transaction |
| Google Calendar → PostgreSQL | Changes made directly in Google arrive automatically via **Google push notifications (webhooks)**, typically within ~5–10 s |
| Recurring events | Stored in Google as **real recurring series** (RFC 5545 `RRULE`); update or delete the whole series |

**Stack:** Python 3.13 · FastAPI · PostgreSQL 17 · SQLAlchemy 2.0 (async / asyncpg) · Alembic · Pydantic v2 · Google Calendar API v3 · OAuth 2.0 · Docker

## Documentation

| Document | Contents |
|---|---|
| [docs/google-oauth-setup.md](docs/google-oauth-setup.md) | Google Cloud project, OAuth consent screen, client ID, test users vs. publishing, troubleshooting |
| [docs/ngrok-setup.md](docs/ngrok-setup.md) | Exposing the local API over HTTPS with ngrok so Google webhooks reach it (install, static domain, verify, troubleshooting) |
| [docs/architecture.md](docs/architecture.md) | Layers, components, request lifecycle, async design, error handling, logging |
| [docs/database.md](docs/database.md) | Database schema (ER diagram), SQLAlchemy models, keys and indexes, Alembic configuration and migrations |
| [docs/synchronization.md](docs/synchronization.md) | Sync mechanism in both directions, loop and duplicate prevention, retry, **expected delay** |
| [docs/api-testing.md](docs/api-testing.md) | Swagger/OpenAPI, endpoints, Bruno collection, automated tests, acceptance scenarios, demo checklist |
| [docs/limitations.md](docs/limitations.md) | Known limitations and assumptions |
| [docs/openapi.json](docs/openapi.json) | Exported OpenAPI spec (importable into Postman) |
| [.env.example](.env.example) | Every configuration variable, without real credentials |

---

## Installation and running

### Prerequisites
- Docker
- [uv](https://docs.astral.sh/uv/) (or Python 3.12+ with pip)
- A Google OAuth client. See [docs/google-oauth-setup.md](docs/google-oauth-setup.md).
- [ngrok](https://ngrok.com/) or another HTTPS tunnel, so Google can reach the webhook

### 1. Start PostgreSQL (separate `db/` folder)
```bash
cd db
cp .env.example .env
docker compose up -d        # PostgreSQL on localhost:5435
cd ..
```

### 2. Expose the API over HTTPS (for Google push notifications)
```bash
ngrok config add-authtoken <YOUR_AUTHTOKEN>             # once
ngrok http 8000 --url=https://your-name.ngrok-free.app  # or just: ngrok http 8000
```
Full guide: [docs/ngrok-setup.md](docs/ngrok-setup.md). Without a public HTTPS URL, everything works except Google → DB sync, which then runs only at startup.

### 3. Configure
```bash
cp .env.example .env
```
Then fill in:

| Variable | Value |
|---|---|
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | from Google Cloud |
| `PUBLIC_BASE_URL` | the ngrok https URL |
| `OAUTH_STATE_SECRET` | `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `TOKEN_ENCRYPTION_KEY` | `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |

### 4. Run the API
Locally:
```bash
uv sync
uv run python main.py
```
Or with Docker (it joins the db network):
```bash
docker compose up --build
```
On startup, **Alembic migrations are applied automatically** (`alembic upgrade head`). An empty database gets its full schema with no manual SQL.

### 5. Connect Google Calendar
Open **http://localhost:8000/auth/google/login** in a browser (or run *01 Auth → Google Login* in Bruno) and approve access. The callback then:
- stores the tokens (encrypted),
- registers the webhook channel,
- imports your existing events.

Check the connection with `GET /auth/google/status`.

### 6. Use it
| | URL |
|---|---|
| Swagger UI | http://localhost:8000/docs |
| ReDoc | http://localhost:8000/redoc |
| Bruno collection | `bruno/google-calendar-sync` (Local / Docker / Ngrok environments) |
| Tests | `uv run pytest -q` |
| Lint / format | `uv run ruff check . && uv run ruff format .` |

---

## REST API

| Method | Endpoint | Description |
|---|---|---|
| POST | `/events` | Create a normal or recurring event |
| GET | `/events` | Retrieve all events (pagination, date range, search, recurring, include_deleted) |
| GET | `/events/{id}` | Retrieve a specific event |
| PATCH | `/events/{id}` | Update an event (the whole series for a recurring event) |
| DELETE | `/events/{id}` | Delete an event (the whole series for a recurring event) |
| GET | `/auth/google/login` | Start Google OAuth 2.0 (`?response_mode=json` returns the URL for API clients) |
| GET | `/auth/google/callback` | OAuth redirect target |
| GET | `/auth/google/status` | Connected account, webhook channel, last sync |
| POST | `/webhooks/google-calendar` | Push-notification receiver (called by Google) |

### Event
```json
{
  "title": "Sprint review",
  "description": "Demo to stakeholders",
  "start_time": "2026-12-15T10:00:00",
  "end_time": "2026-12-15T11:00:00",
  "timezone": "Asia/Kolkata",
  "location": "Room 1",
  "recurrence": { "frequency": "WEEKLY", "interval": 2, "count": 6 }
}
```

| `recurrence` field | Values |
|---|---|
| `frequency` | `DAILY`, `WEEKLY`, `MONTHLY` |
| `interval` | custom repetition interval, 1–999 (default 1) |
| `end_date` | recurrence end date (inclusive); cannot be combined with `count` |
| `count` | fixed number of occurrences, 1–1000; cannot be combined with `end_date` |

Leave out `recurrence` for a single event. In PATCH, `"recurrence": null` turns a series back into a single event.

Responses include `id` (the local id), `google_event_id`, `source` (`api`/`google`), `sync_status` and `is_deleted`. Errors have the shape `{"error_code": "...", "detail": "..."}`.

---

## Project structure

```
app/
├── apis/            routers: events, auth (OAuth 2.0), webhooks
├── services/        business logic and sync: event, outbound/inbound sync, webhook channels,
│                    scheduler, retry worker, background jobs, Google auth
├── db_layer/        async engine/session (SqlContext) + repositories
├── models/          SQLAlchemy ORM models
├── schema_models/   Pydantic request/response models
├── lib/             Google Calendar client, OAuth, recurrence (RRULE), crypto, errors, migrations runner
└── middlewares/     request logging
migrations/          Alembic env + versioned migrations
db/                  docker-compose for PostgreSQL (separate from the API)
bruno/               Bruno API collection with environments
docs/                documentation
tests/               unit + integration tests (fake Google Calendar)
config.py · main.py · Dockerfile · docker-compose.yaml · alembic.ini · .env.example
```
