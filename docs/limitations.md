# Known Limitations and Assumptions

## Assumptions

| # | Assumption |
|---|---|
| 1 | One Google calendar per connected account: `primary` by default, configurable with `GOOGLE_CALENDAR_ID` |
| 2 | The REST API works on the **most recently connected** Google account. The spec asks for OAuth 2.0 with Google, not for user accounts in this API, so there is no separate API login. |
| 3 | `start_time` / `end_time` without an offset are interpreted in the event's `timezone`. Values with an offset are respected as given. |
| 4 | Event ids in the API are local UUIDs. The Google id is returned as `google_event_id`. |
| 5 | Deletions are **soft deletes** (`is_deleted`, `deleted_at`). Deleted events are hidden unless `include_deleted=true`. |
| 6 | Google is the source of truth when an event is deleted there while being edited through the API (`409`) |
| 7 | Recurrence end date (`end_date`) is inclusive, in the event's time zone |

## Limitations

| Area | Limitation | Possible improvement |
|---|---|---|
| Webhook reachability | Google only notifies a public **HTTPS** URL. Locally this needs ngrok, and `PUBLIC_BASE_URL` must be updated when the tunnel URL changes. Without it, Google → DB changes are only picked up at startup. | Deploy to a host with a fixed domain |
| Notification delivery | Google doesn't guarantee delivery time (typically a few seconds). An undelivered notification is caught up by the next notification or restart. | An optional low-frequency safety sync |
| Access control | Anyone who can reach the API can read and change the connected account's events | Add the API's own authentication (e.g. JWT) and scope `/events` per user; the schema is already keyed by account |
| Multiple accounts | Several accounts can be connected and synced in the background, but `/events` serves only the active (latest) one | Select the account per request once API auth exists |
| Recurrence patterns | The API accepts DAILY / WEEKLY / MONTHLY with interval, end date or count (as required). Rules created in Google beyond that (e.g. `BYDAY=MO,WE,FR`, yearly) are synced and stored verbatim in `recurrence_rules`, with `recurrence = null`. | Extend `RecurrenceConfig` |
| Single occurrences | Modified or cancelled occurrences made in Google are synced and linked to their series. Editing or deleting a single occurrence through the API (optional bonus) is not implemented. | `PATCH/DELETE /events/{id}/occurrences/{original_start}` |
| Listing recurring events | A series is one row. Date filters apply to its first occurrence, and occurrences are not expanded. | Expand via Google `events.instances` |
| All-day events | Synced from Google (`is_all_day=true`). The API creates timed events only. | `all_day` flag in the API |
| Conflict resolution | Last write wins. Google's etag (`If-Match`) is not used for optimistic locking. | Send `If-Match` on PATCH and return `409` on mismatch |
| Google OAuth app status | In **Testing** mode only listed test users can log in, and refresh tokens expire after 7 days. Publishing the app removes both limits but shows the "unverified app" screen. | Google app verification |
| Background jobs | Run inside the API process (asyncio tasks). With several API replicas, each runs them. This is safe (locks, `SKIP LOCKED`, idempotent upserts) but redundant. | A separate worker process or leader election |
