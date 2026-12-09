# Synchronization Mechanism

Two-way sync between Google Calendar and PostgreSQL, fully automatic.

| Direction | Trigger | Mechanism |
|---|---|---|
| REST API → Google + DB | the API call itself | one DB transaction around the Google call |
| Google → DB | Google **push notification** (webhook) | incremental pull with Google's `syncToken` |
| Failed API → Google writes | background retry worker | exponential backoff |
| Missed changes while the app was down | application startup | catch-up incremental sync |

No REST endpoint ever has to be called by hand to sync.

---

## 1. REST API → Google Calendar + PostgreSQL

`app/services/event_service.py`, `app/services/outbound_sync_service.py`

```mermaid
flowchart TD
    A[POST / PATCH / DELETE /events] --> B[Write row with sync_status = pending_*<br/>flush, NOT committed]
    B --> C{Call Google<br/>insert / patch / delete}
    C -->|success| D[store etag + updated<br/>sync_status = synced<br/>COMMIT]
    C -->|transient: network, 5xx, 429<br/>after 3 in-call retries| E[keep pending_*<br/>next_retry_at = now + backoff<br/>COMMIT]
    C -->|permanent: 4xx| F[ROLLBACK<br/>return 422 / 502]
    C -->|update of an event deleted in Google| G[ROLLBACK, mark row deleted<br/>return 409]
    E --> R[Retry worker pushes it later]
```

| Operation | Google call | Database |
|---|---|---|
| Create | `events.insert` with **our own id** (local UUID in hex) | new row, `source=api` |
| Update | `events.patch` (whole series for a recurring event) | row updated |
| Delete | `events.delete` (whole series for a recurring event) | `is_deleted=true`; the series' occurrences are deleted too |

**Recurring events** are sent as one event with `recurrence: ["RRULE:..."]`, so Google shows a real series.

| Request `recurrence` | Google `RRULE` |
|---|---|
| `{"frequency":"DAILY","count":10}` | `RRULE:FREQ=DAILY;COUNT=10` |
| `{"frequency":"WEEKLY","interval":2,"end_date":"2027-03-31"}` (Asia/Kolkata) | `RRULE:FREQ=WEEKLY;INTERVAL=2;UNTIL=20270331T182959Z` |
| `{"frequency":"MONTHLY","count":6}` | `RRULE:FREQ=MONTHLY;COUNT=6` |
| `null` in a PATCH | `recurrence: []`, which turns the series back into a single event |

`UNTIL` is the last second of `end_date` in the event's time zone, converted to UTC, as RFC 5545 requires for timed events.

### Retry worker
`app/services/retry_service.py`. Runs every `RETRY_WORKER_INTERVAL_SECONDS` (30 s).

| Behaviour | Detail |
|---|---|
| Selection | `sync_status != synced AND next_retry_at <= now`, with `FOR UPDATE SKIP LOCKED` so multiple workers are safe |
| Backoff | `RETRY_BASE_DELAY_SECONDS × 2^(attempt-1)`, capped at 1 h, up to `RETRY_MAX_ATTEMPTS` (8) |
| Idempotent create | If an earlier insert reached Google but its response was lost, Google answers `409`. The worker then patches the existing event instead of creating a duplicate. |
| Permanent error | The row stops retrying and the error is kept in `last_sync_error` |

---

## 2. Google Calendar → PostgreSQL

`app/apis/webhooks.py`, `app/services/webhook_channel_service.py`, `app/services/sync_scheduler.py`, `app/services/inbound_sync_service.py`

```mermaid
sequenceDiagram
    participant U as User (calendar.google.com)
    participant G as Google Calendar
    participant W as POST /webhooks/google-calendar
    participant S as SyncScheduler
    participant I as InboundSyncService
    participant DB as PostgreSQL
    U->>G: create / edit / delete event
    G->>W: notification (headers only, no event data)
    W->>W: verify channel id + secret token (403/404 if invalid)
    W-->>G: 200 OK (immediately)
    W->>S: request_sync(account)
    S->>I: sync_account (one at a time per account)
    I->>G: events.list?syncToken=…&singleEvents=false&showDeleted=true
    G-->>I: only the changes since the last sync + nextSyncToken
    I->>DB: upsert each item / soft-delete cancelled ones
    I->>DB: save nextSyncToken (after all pages)
```

### Push channel lifecycle
| Step | When |
|---|---|
| `events.watch` with a random channel id and a secret token | after OAuth login, and at startup if no valid channel exists |
| Google sends `X-Goog-Resource-State: sync` | handshake only, ignored |
| Renewal | a background job checks every 15 min and re-creates the channel when it expires within 6 h (max lifetime about 7 days), then stops the old channel |
| After a restart | the channel is re-validated and one catch-up sync runs |

### Processing each changed item
| Case | Action |
|---|---|
| Unknown id, active | **insert** (`source=google`) |
| Known id, different etag | **update** |
| Known id, same etag | **skip** (`unchanged`): this is the echo of our own API write |
| Google `updated` older than the stored value | **skip** (`stale`) |
| Local row has a pending change (`sync_status != synced`) | **skip**: the local change wins and is pushed by the retry worker |
| `status = cancelled`, known row | **soft delete**. For a series, its occurrences are deleted too. |
| Cancelled single occurrence of a known series | stored as a deleted occurrence linked to the series |
| Modified single occurrence (`recurringEventId`) | upserted and linked via `parent_event_id` |
| Recurrence rule changed in Google | `recurrence_rules` and the structured `recurrence` are updated |
| Sync token expired (`410 Gone`) | automatic **full re-sync**. Rows no longer in Google are soft-deleted. |

Each item is applied inside a SAVEPOINT, so one malformed event cannot block the rest.

---

## 3. Preventing sync loops and duplicates

| Risk | Prevention |
|---|---|
| Our API write comes back through the webhook | We store the `etag` Google returns. An inbound item with the same etag is skipped. Inbound sync **never writes to Google**. |
| The same notification, page or token processed twice | Upsert on **UNIQUE (`account_id`, `calendar_id`, `google_event_id`)** + etag comparison |
| A retried create duplicates the event | Client-generated Google id, so Google returns `409`, which we reconcile |
| A webhook arrives before our create commits | We chose the Google id up front, so the webhook maps to the same row (the unique key blocks a second row) |
| Concurrent syncs for one account | per-account lock + scheduler coalescing (one running, at most one queued) |
| Older data overwriting newer data | `google_updated_at` comparison |
| Simultaneous edit in Google and via the API | API PATCH on an event deleted in Google → `409` and the row is marked deleted. Otherwise the last write wins, and a pending local change wins over an incoming one until it is pushed. |

---

## 4. Expected synchronization delay

Measured against a real Google Calendar during testing:

| Direction | Typical delay | Notes |
|---|---|---|
| API → Google | **immediate** (~0.3–1 s, inside the request) | the response already reflects Google's state |
| API → Google, Google temporarily down | 30 s, then exponential backoff | `sync_status` shows `pending_*` meanwhile |
| Google → DB (create, update, delete, series change) | **~5–10 s** (measured 8–10 s in end-to-end tests) | almost all of it is Google's notification delivery time; processing takes < 1 s |
| Google → DB, app was down | at the next startup | catch-up sync |

Google does not guarantee a delivery time for push notifications. A notification Google never delivers is still picked up by the **next** notification or the next restart, because the `syncToken` returns *every* change since the last successful sync.

---

## 5. Failure handling

| Failure | Behaviour |
|---|---|
| Network error / 5xx / 429 / rate-limit 403 | 3 in-call retries with exponential backoff + jitter, then a pending row for the retry worker |
| Access token expired | refreshed proactively, plus one forced refresh on `401` |
| Refresh token revoked | account deactivated; `401 GOOGLE_AUTH_REQUIRED` |
| Google rejects the payload (4xx) | transaction rolled back; `422`/`502` with Google's message |
| Inbound sync crashes mid-way | the sync token is not advanced, so the next run reprocesses safely (idempotent) |
| Forged webhook | unknown channel → `404`; wrong token or resource → `403` |
