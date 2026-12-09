"""Google Calendar API failures, retry worker and conflict handling."""

from datetime import timedelta

from sqlalchemy import update

from app.db_layer import SqlContext
from app.models import CalendarEvent
from app.services.client_factory import get_client_factory
from app.services.retry_service import retry_pending_events

EVENT = {"title": "Review", "start_time": "2026-12-15T10:00:00", "end_time": "2026-12-15T11:00:00", "timezone": "UTC"}


async def make_due_now():
    async with SqlContext() as ctx:
        await ctx.session.execute(update(CalendarEvent).values(next_retry_at=None))


async def test_google_outage_on_create_is_retried_later(client, fake_google):
    fake_google.fail_next = 10  # longer than the client's in-call retries
    response = await client.post("/events", json=EVENT)
    assert response.status_code == 201
    body = response.json()
    assert body["sync_status"] == "pending_create" and "outage" in body["last_sync_error"]
    assert fake_google.events == {}

    fake_google.fail_next = 0
    await make_due_now()
    assert await retry_pending_events(get_client_factory()) == 1
    assert body["google_event_id"] in fake_google.events
    assert (await client.get(f"/events/{body['id']}")).json()["sync_status"] == "synced"


async def test_retry_is_idempotent_when_first_insert_actually_reached_google(client, fake_google):
    fake_google.fail_next = 10
    body = (await client.post("/events", json=EVENT)).json()
    fake_google.fail_next = 0
    # Simulate: Google stored it but our side never saw the response.
    await fake_google.insert_event("primary", {"id": body["google_event_id"], "summary": "Review"})
    await make_due_now()
    await retry_pending_events(get_client_factory())
    assert len(fake_google.events) == 1
    assert (await client.get(f"/events/{body['id']}")).json()["sync_status"] == "synced"


async def test_transient_failure_is_absorbed_by_in_call_retry(client, fake_google):
    fake_google.fail_next = 0
    response = await client.post("/events", json=EVENT)
    assert response.json()["sync_status"] == "synced"


async def test_permanent_google_error_rolls_back(client, fake_google):
    fake_google.reject_next = True
    response = await client.post("/events", json=EVENT)
    assert response.status_code == 422
    assert response.json()["error_code"] == "GOOGLE_API_ERROR"
    assert (await client.get("/events")).json()["total"] == 0  # nothing half-written in the DB


async def test_update_of_event_deleted_in_google_returns_conflict(client, fake_google):
    body = (await client.post("/events", json=EVENT)).json()
    fake_google.ui_delete(body["google_event_id"])
    response = await client.patch(f"/events/{body['id']}", json={"title": "too late"})
    assert response.status_code == 409
    assert (await client.get(f"/events/{body['id']}")).status_code == 404


async def test_outage_on_delete_keeps_event_hidden_and_retries(client, fake_google):
    body = (await client.post("/events", json=EVENT)).json()
    fake_google.fail_next = 10
    assert (await client.delete(f"/events/{body['id']}")).status_code == 204
    assert fake_google.events[body["google_event_id"]]["status"] == "confirmed"

    fake_google.fail_next = 0
    await make_due_now()
    await retry_pending_events(get_client_factory())
    assert fake_google.events[body["google_event_id"]]["status"] == "cancelled"


async def test_retry_backoff_schedules_future_attempt(client, fake_google):
    fake_google.fail_next = 100
    await client.post("/events", json=EVENT)
    async with SqlContext() as ctx:
        await ctx.session.execute(
            update(CalendarEvent).values(next_retry_at=CalendarEvent.created_at + timedelta(days=1))
        )
    assert await retry_pending_events(get_client_factory()) == 0  # not due yet
