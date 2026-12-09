# Architecture

## Overview

```mermaid
flowchart LR
    Client[REST client / Swagger / Bruno] -->|/events| API[FastAPI app]
    API -->|SQLAlchemy async| PG[(PostgreSQL)]
    API -->|events.insert/patch/delete| GC[Google Calendar API]
    GC -->|push notification| WH[/webhooks/google-calendar/]
    WH --> SCH[Sync scheduler]
    SCH -->|events.list?syncToken| GC
    SCH -->|upsert| PG
    RW[Retry worker] -->|pending rows| GC
    RW --> PG
    CR[Channel renewal] -->|events.watch| GC
```

| Path | Direction | Mechanism |
|---|---|---|
| REST API → PostgreSQL + Google | outbound | synchronous inside the request, in one DB transaction |
| Google → PostgreSQL | inbound | Google push notification (webhook), then an incremental `syncToken` pull |
| Failed outbound writes | outbound | background retry worker with exponential backoff |

## Layers

The code follows a layered structure: **apis → services → db_layer → models**.

```
apis/            HTTP only: routing, request parsing, status codes
  └─ services/   business rules, transactions, Google calls
       └─ db_layer/   repositories: all SQL lives here
            └─ models/   SQLAlchemy ORM tables
schema_models/   Pydantic request/response models (separate from ORM models)
lib/             reusable infrastructure: Google client, OAuth, recurrence, crypto, errors
middlewares/     request logging
```

| Folder | Files | Responsibility |
|---|---|---|
| `app/apis` | `events.py`, `auth.py`, `webhooks.py` | Routers. Thin: they validate input and call one service method. |
| `app/services` | `event_service.py` | REST API → DB + Google, in a single transaction |
| | `outbound_sync_service.py` | Push one pending row to Google; mark synced or schedule a retry |
| | `inbound_sync_service.py` | Google → DB incremental and full sync, upsert, soft delete |
| | `webhook_channel_service.py` | Create, renew and stop `events.watch` channels; verify notifications |
| | `sync_scheduler.py` | Runs inbound syncs in the background, at most one per account, coalescing bursts |
| | `retry_service.py` | Picks pending rows (`FOR UPDATE SKIP LOCKED`) and re-pushes them |
| | `background_jobs.py` | Lifespan tasks: startup catch-up, channel renewal loop, retry loop |
| | `google_auth_service.py` | OAuth login, encrypted token storage, access-token refresh |
| | `client_factory.py` | Builds a Google client per account; swappable for tests |
| `app/db_layer` | `sql_context.py`, `*_repo.py` | Async engine and session, `SqlContext` (commit/rollback), repositories |
| `app/models` | `google_account.py`, `calendar_event.py`, `calendar_sync_state.py` | ORM tables |
| `app/schema_models` | `event.py`, `auth.py` | Pydantic v2 request and response models |
| `app/lib` | `google_calendar_client.py` | Async Calendar REST client: retries, 401 → refresh, error mapping |
| | `google_event_mapper.py` | Converts a DB row ↔ a Google event resource |
| | `recurrence.py` | Converts the recurrence config ↔ RFC 5545 `RRULE` |
| | `google_oauth.py`, `oauth_state.py`, `crypto.py` | OAuth 2.0 helpers |
| | `custom_exceptions.py`, `exception_handler.py` | Domain errors → HTTP status codes |
| | `migrations.py` | Runs `alembic upgrade head` at startup |
| `migrations/` | `env.py`, `versions/` | Alembic (async), version-controlled migrations |
| `db/` | `docker-compose.yml` | Standalone PostgreSQL, separate from the API |
| `tests/` | unit + integration | 41 tests with an in-memory fake Google Calendar |

## Request lifecycle (example: `POST /events`)

```mermaid
sequenceDiagram
    participant C as Client
    participant A as apis/events.py
    participant S as EventService
    participant DB as PostgreSQL
    participant G as Google Calendar
    C->>A: POST /events (JSON)
    A->>A: Pydantic validation (422 on error)
    A->>S: create_event(request)
    S->>DB: INSERT row, sync_status=pending_create (flush, not committed)
    S->>G: events.insert (id = local UUID hex)
    alt success
        G-->>S: event + etag
        S->>DB: sync_status=synced, store etag -> COMMIT
        S-->>C: 201 + event
    else Google temporarily down (after 3 retries)
        S->>DB: keep pending_create + next_retry_at -> COMMIT
        S-->>C: 201 + sync_status=pending_create
    else Google rejects (4xx)
        S->>DB: ROLLBACK
        S-->>C: 422 / 502 error
    end
```

## Async and non-blocking design

| Concern | Choice |
|---|---|
| Database | `asyncpg` + SQLAlchemy `AsyncSession`, pooled. `eager_defaults` avoids lazy loads after commit. |
| Google API | `httpx.AsyncClient`: one shared pool, 15 s timeout |
| Alembic (synchronous library) | run in a worker thread with `asyncio.to_thread` at startup |
| Webhook | returns `200` immediately. The sync runs as a background task. |
| Background work | `asyncio` tasks started and stopped in the FastAPI lifespan |

## Error handling

Domain exceptions (`app/lib/custom_exceptions.py`) are mapped to HTTP responses in one place (`app/lib/exception_handler.py`). Every error has the same shape: `{"error_code": "...", "detail": "..."}`.

| Exception | HTTP |
|---|---|
| Pydantic validation | 422 |
| `InvalidDataException` | 422 |
| `RecordNotFoundError` | 404 |
| `ConflictError` (event deleted in Google meanwhile) | 409 |
| `OAuthStateError` | 400 |
| `GoogleAuthRequiredError` | 401 |
| `ForbiddenError` (bad webhook token) | 403 |
| `GoogleApiError` | 422 if Google said 400, otherwise 502 |
| `GoogleUnavailableError` | 503 (only if not absorbed into a retry) |
| `SQLAlchemyError` / unexpected | 500, logged with a stack trace |

## Logging

| What | Where | Example |
|---|---|---|
| Every request | `middlewares/logging_middleware.py` | `PATCH /events/… -> 200 (312.4 ms) [req=ab12…]`, plus an `x-request-id` response header |
| Sync runs | `inbound_sync_service.py` | `Incremental sync finished for account …: {'created': 1, 'unchanged': 2}` |
| Google failures, retries, token refresh, channel lifecycle | services and `lib` | logged at WARNING or INFO |

The level is configurable with `LOG_LEVEL`.

## Configuration and security

| Concern | Implementation |
|---|---|
| Configuration source | All settings come from environment variables via `config.py` (pydantic-settings). `.env` is gitignored, and `.env.example` documents every key. |
| OAuth tokens | encrypted at rest |
| OAuth `state` | HMAC-signed |
| Webhook token | compared in constant time |
| CORS | `CORS_ALLOW_ORIGINS` (default `*`) |

## Deployment

| Component | How it runs |
|---|---|
| PostgreSQL | `db/docker-compose.yml`. It creates the network `gcal-sync-network`. |
| API | `Dockerfile` + `docker-compose.yaml`. It joins that network and reaches Postgres as `gcal-sync-postgres:5432`. |
| Migrations | applied automatically when the container starts |
