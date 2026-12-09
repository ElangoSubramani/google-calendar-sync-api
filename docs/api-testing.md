# API Documentation and Testing

## Swagger / OpenAPI

| What | Where |
|---|---|
| Swagger UI (interactive) | http://localhost:8000/docs |
| ReDoc | http://localhost:8000/redoc |
| OpenAPI JSON (live) | http://localhost:8000/openapi.json |
| OpenAPI JSON (exported, can be imported into Postman / Insomnia) | [`docs/openapi.json`](openapi.json) |

`POST /events` and `PATCH /events/{id}` have ready-made request examples in Swagger's **Examples** dropdown: single event, daily ×10, every 2 weeks until a date, monthly ×6, every 3 days, change the series rule, remove recurrence.

Regenerate the export after API changes:
```bash
curl -s localhost:8000/openapi.json | python -m json.tool > docs/openapi.json
```

## Endpoints

| Method | Endpoint | Success | Errors |
|---|---|---|---|
| POST | `/events` | 201 | 401, 422, 502 |
| GET | `/events` | 200 | 401, 422 |
| GET | `/events/{id}` | 200 | 401, 404, 422 |
| PATCH | `/events/{id}` | 200 | 401, 404, 409, 422, 502 |
| DELETE | `/events/{id}` | 204 | 401, 404, 502 |
| GET | `/auth/google/login` | 307 (or 200 with `?response_mode=json`) | 500 if OAuth isn't configured |
| GET | `/auth/google/callback` | 200 | 400, 401 |
| GET | `/auth/google/status` | 200 | |
| POST | `/webhooks/google-calendar` | 200 | 403, 404, 422 |

### `GET /events` query parameters
| Param | Example | Meaning |
|---|---|---|
| `page`, `per_page` | `1`, `20` | pagination (`per_page` ≤ 100) |
| `start_from`, `start_to` | `2026-12-01T00:00:00Z` | date range |
| `search` | `sprint` | title or description contains |
| `recurring` | `true` / `false` | only series / only single events |
| `include_deleted` | `true` | include soft-deleted events |

### Response fields (event)
`id`, `google_event_id`, `title`, `description`, `start_time`, `end_time` (in the event's time zone), `timezone`, `location`, `is_all_day`, `recurrence`, `recurrence_rules`, `recurring_event_id`, `status`, `source` (`api`/`google`), `sync_status`, `last_sync_error`, `is_deleted`, `created_at`, `updated_at`.

## Bruno collection

`bruno/google-calendar-sync/`. Open the folder in [Bruno](https://www.usebruno.com/).

| Environment | `baseUrl` |
|---|---|
| Local | `http://localhost:8000` |
| Docker | `http://127.0.0.1:8000` |
| Ngrok | your ngrok https URL |

| Folder | Requests |
|---|---|
| 01 Auth | **Google Login** (opens the browser consent screen), **Connection Status**, 2 negative callback checks |
| 02 Events | create, list, list with filters, get, update, delete, get-after-delete (404), list including deleted |
| 03 Recurring Events | daily ×10, every 2 weeks until a date, monthly ×6, every 3 days; list recurring; update series; remove recurrence; delete series |
| 04 Validation & Errors | end before start, invalid time zone, end_date + count, unsupported frequency, missing title, unknown field, empty PATCH, unknown id (404), invalid id |
| 05 Webhook | forged channel (404), missing headers (422) |

Create requests store ids in variables (`event_id`, `series_id`, …) that the following requests use. Every request has assertions.

CLI: `npx @usebruno/cli run --env Local` (inside the collection folder).

## Automated tests

```bash
cd db && docker compose up -d && cd ..
uv sync
uv run pytest -q          # 41 tests
```

- They use a separate database, `calendar_sync_test`, created automatically, with its schema built by the migrations.
- Google is replaced by an in-memory fake (`tests/fake_google.py`) that supports sync tokens, failure injection, and "user edits in the Google UI".

| File | Covers |
|---|---|
| `tests/unit/test_recurrence.py` | RRULE building and parsing, round trips, validation |
| `tests/unit/test_google_client.py` | 401 → token refresh, retries on 429/5xx, outage, 404/410 mapping |
| `tests/integration/test_events_api.py` | CRUD, recurring series, pagination and filters, validation, no account → 401 |
| `tests/integration/test_inbound_sync.py` | Google create/update/delete → DB, recurring series and occurrences, all-day, expired sync token, webhook trigger, no duplicates, no loops |
| `tests/integration/test_failures_and_retry.py` | Google outage → pending → retry, idempotent retry, rollback on 4xx, 409 conflict |
| `tests/integration/test_migrations.py` | models match migrations; `upgrade head` is repeatable |

## Acceptance scenarios

All were verified end to end against a **real Google Calendar** as well as by the automated tests.

| Scenario | Expected | How it is met |
|---|---|---|
| Create an event through the REST API | appears in PostgreSQL and Google Calendar | `EventService.create_event` → `events.insert` → commit |
| Create a recurring event | actual recurring series in Google | single event with an `RRULE` |
| Update an event through the API | both systems updated | `events.patch` in the same transaction |
| Delete an event through the API | both reflect the deletion | `events.delete` + soft delete |
| Create an event directly in Google | appears in PostgreSQL automatically | webhook → incremental sync → insert (~5–10 s) |
| Update an event directly in Google | DB record updated automatically | webhook → upsert |
| Delete an event directly in Google | DB reflects the deletion | webhook → soft delete |
| Modify a recurring series | both systems reflect it | API PATCH (series), or inbound sync of the master and its occurrences |
| Process the same sync data several times | no duplicate records | unique key + upsert + etag |
| Google Calendar API failure | handled gracefully | retries → pending row → retry worker; clear error codes |
| Start with an empty database | schema created by migrations | `alembic upgrade head` at startup |
| Modify an ORM model | Alembic can generate the migration | `alembic revision --autogenerate` (+ drift test) |
| Apply a new migration | schema updated without data loss | additive migrations, applied on startup |
| Restart the application | events and sync keep working | data in Postgres; channel re-validated; catch-up sync |

## Demo video checklist

Suggested order for the demonstration video:

1. `cd db && docker compose up -d`, then `uv run python main.py`. Show the log line "Applying database migrations … schema is up to date".
2. Show the tables in Postgres (`\dt`) and `alembic current`.
3. `ngrok http 8000`, then `/auth/google/login` in the browser, then the callback JSON with `webhook_enabled: true`.
4. Swagger: create a single event, and show it in Google Calendar and in the DB.
5. Create a weekly recurring event, and show the series in Google Calendar.
6. PATCH the event and the series, and show both updated in Google.
7. DELETE, and show it gone from Google and `is_deleted=true` in the DB.
8. In Google Calendar: create, edit and delete an event, and a series. Show the webhook log lines and the DB rows updating within seconds.
9. Restart the API. Show that the catch-up sync runs and the data is still there.
10. Run `uv run pytest -q` (41 passed) and the Bruno collection.
