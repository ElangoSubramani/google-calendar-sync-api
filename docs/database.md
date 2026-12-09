# Database Schema, ORM Models and Migrations

PostgreSQL 17. Every table is defined as a SQLAlchemy 2.0 ORM model (`app/models/`) and created **only** through Alembic migrations (`migrations/versions/`).

## Tables

| Table | Model | Purpose |
|---|---|---|
| `google_accounts` | `GoogleAccount` | Google users connected via OAuth 2.0, with encrypted tokens |
| `calendar_events` | `CalendarEvent` | Local copy of every event, the local ↔ Google id mapping, recurrence, sync state |
| `calendar_sync_states` | `CalendarSyncState` | Per account and calendar: the Google `syncToken` and the push channel |
| `alembic_version` | (Alembic) | Currently applied migration revision |

## Entity-relationship diagram

```mermaid
erDiagram
    google_accounts ||--o{ calendar_events : "has"
    google_accounts ||--o{ calendar_sync_states : "has"
    calendar_events ||--o{ calendar_events : "series has occurrences (parent_event_id)"

    google_accounts {
        uuid id PK
        varchar email UK
        varchar google_subject UK
        text access_token_encrypted
        text refresh_token_encrypted
        timestamptz token_expires_at
        text scopes
        varchar calendar_id
        bool is_active
    }
    calendar_events {
        uuid id PK "local event id"
        uuid account_id FK
        varchar calendar_id
        varchar google_event_id "UK with account_id + calendar_id"
        varchar google_etag
        timestamptz google_updated_at
        varchar title
        text description
        varchar location
        timestamptz start_at
        timestamptz end_at
        varchar timezone
        bool is_all_day
        varchar status
        varchar source
        jsonb recurrence
        text_array recurrence_rules
        varchar recurring_event_id
        uuid parent_event_id FK
        bool is_deleted
        varchar sync_status
        int sync_attempts
        timestamptz next_retry_at
    }
    calendar_sync_states {
        uuid id PK
        uuid account_id FK
        varchar calendar_id
        text sync_token
        varchar channel_id UK
        varchar channel_token
        timestamptz channel_expires_at
    }
```

## `google_accounts`

| Column | Type | Notes |
|---|---|---|
| `id` | UUID | **PK** |
| `email` | varchar(320) | **UNIQUE** |
| `google_subject` | varchar(255) | **UNIQUE**, Google's stable user id (`sub`) |
| `access_token_encrypted` | text | Fernet-encrypted |
| `refresh_token_encrypted` | text | Fernet-encrypted |
| `token_expires_at` | timestamptz | access-token expiry, used for proactive refresh |
| `scopes` | text | scopes Google actually granted |
| `calendar_id` | varchar(255) | default `primary` |
| `is_active` | bool | `false` after the refresh token is revoked |
| `created_at`, `updated_at` | timestamptz | server defaults |

## `calendar_events`

| Column | Type | Notes |
|---|---|---|
| `id` | UUID | **PK**: the **local event id** used in `/events/{id}` |
| `account_id` | UUID | **FK → google_accounts.id**, `ON DELETE CASCADE`, indexed |
| `calendar_id` | varchar | Google calendar id |
| `google_event_id` | varchar | **Google event id**. For API-created events, the local UUID in hex. |
| `google_ical_uid` | varchar | |
| `google_etag` | varchar | last etag seen from Google: loop and duplicate prevention |
| `google_updated_at` | timestamptz | Google's `updated`: stale-update protection |
| `title`, `description`, `location` | | event fields |
| `start_at`, `end_at` | timestamptz | stored as UTC instants. **CHECK `end_at >= start_at`** |
| `timezone` | varchar(64) | IANA zone the event is expressed in |
| `is_all_day` | bool | all-day events created in Google |
| `status` | varchar | `confirmed` / `tentative` / `cancelled` |
| `source` | varchar | `api` / `google`: where the event was first created |
| `recurrence` | JSONB | structured config `{frequency, interval, end_date, count}` |
| `recurrence_rules` | text[] | raw RFC 5545 lines exactly as stored in Google (`RRULE:…`, `EXDATE:…`) |
| `recurring_event_id` | varchar | for one modified or cancelled occurrence: the Google id of its series. Indexed. |
| `parent_event_id` | UUID | **FK → calendar_events.id** (self), `ON DELETE SET NULL`. Indexed. |
| `original_start_at` | timestamptz | original start of that occurrence |
| `is_deleted`, `deleted_at` | bool, timestamptz | **soft delete** |
| `sync_status` | varchar | `synced` / `pending_create` / `pending_update` / `pending_delete` |
| `sync_attempts`, `next_retry_at`, `last_sync_error`, `last_synced_at` | | retry bookkeeping |
| `created_at`, `updated_at` | timestamptz | |

**Constraints and indexes**

| Name | Definition | Purpose |
|---|---|---|
| `pk_calendar_events` | PK `id` | |
| `uq_calendar_events_account_calendar_google_event` | UNIQUE (`account_id`, `calendar_id`, `google_event_id`) | **local ↔ Google mapping, and no duplicates on sync** (upsert target) |
| `ck_calendar_events_end_after_start` | CHECK `end_at >= start_at` | data integrity |
| `ix_calendar_events_account_start` | (`account_id`, `start_at`) | listing and date filters |
| `ix_calendar_events_sync_retry` | (`sync_status`, `next_retry_at`) | retry worker scan |
| `ix_calendar_events_account_id`, `…_recurring_event_id`, `…_parent_event_id` | single-column | FK and series lookups |

## `calendar_sync_states`

| Column | Type | Notes |
|---|---|---|
| `id` | UUID | **PK** |
| `account_id` | UUID | **FK → google_accounts.id**, `ON DELETE CASCADE` |
| `calendar_id` | varchar | **UNIQUE (`account_id`, `calendar_id`)** |
| `sync_token` | text | Google `nextSyncToken`, saved only after all pages are stored |
| `last_full_sync_at`, `last_incremental_sync_at` | timestamptz | |
| `channel_id` | varchar(64) | **UNIQUE**, the active push channel |
| `channel_resource_id` | varchar | from `events.watch` |
| `channel_token` | varchar | secret Google echoes in `X-Goog-Channel-Token` |
| `channel_expires_at` | timestamptz | renewed before expiry |
| `last_message_number` | bigint | `X-Goog-Message-Number` |

## Design decisions

| Decision | Reason |
|---|---|
| UUID primary keys | Generated in the application, so the Google event id is known **before** calling Google. That makes inserts idempotent. |
| `timestamptz` everywhere | Instants are stored in UTC. The event's IANA zone is kept separately so responses and Google see local times. |
| Enums stored as `VARCHAR` (`native_enum=False`) | Adding an enum value needs no PostgreSQL `ALTER TYPE` migration |
| Soft delete | "Removed or marked as deleted". Keeps history and makes deletes idempotent. |
| JSONB + `text[]` for recurrence | Structured config for the API; raw RRULE lines for an exact round trip with Google |
| Naming convention on `MetaData` | Deterministic constraint names, so autogenerated migrations are stable |

## Transactions and sessions

| Where | How |
|---|---|
| API requests | One `AsyncSession` per request (`get_db_session` dependency) |
| Background code | `async with SqlContext()`: commits on success, rolls back on any exception, always closes |
| `EventService` | Commits or rolls back explicitly around the Google call (see [synchronization](synchronization.md)) |
| Inbound sync | Each Google item is applied inside a **SAVEPOINT** (`begin_nested`), so one bad item cannot roll back the page |

## Alembic migrations

| File | Role |
|---|---|
| `alembic.ini` | config. The DB URL comes from `config.py` (env vars), never from the ini file. |
| `migrations/env.py` | async engine; `compare_type=True`; takes `pg_advisory_xact_lock` so concurrent app starts can't race |
| `migrations/versions/` | version-controlled revisions, named `YYYY_MM_DD_HHMM_<slug>.py` |

**Current revisions**

| Revision | Parent | File | Description |
|---|---|---|---|
| `88441bd80b21` (head) | base | `2026_12_09_1239_initial_schema.py` | creates `google_accounts`, `calendar_events`, `calendar_sync_states` with all keys, indexes and constraints |

### Workflow

```bash
# applied automatically on app start (RUN_MIGRATIONS_ON_STARTUP=true), or manually:
uv run alembic upgrade head

# after changing an ORM model:
uv run alembic revision --autogenerate -m "add color to events"
uv run alembic upgrade head        # or just restart the app

uv run alembic current             # applied revision
uv run alembic history             # all revisions
uv run alembic check               # fails if models and migrations differ
uv run alembic downgrade -1        # roll back one revision
```

- **Empty database:** starting the app creates the whole schema. No manual SQL is needed.
- **Data preservation:** autogenerated migrations use `ADD COLUMN`, `CREATE INDEX` and so on, which keep existing rows. For a new `NOT NULL` column, give it a `server_default` (or backfill in the migration) so existing rows stay valid.
- **Drift check:** `tests/integration/test_migrations.py` fails if the models change without a migration.
