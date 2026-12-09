"""REST API -> PostgreSQL + Google Calendar."""

from sqlalchemy import func, select

from app.db_layer import SqlContext
from app.models import CalendarEvent

EVENT = {
    "title": "Sprint planning",
    "description": "Plan sprint 12",
    "start_time": "2026-12-15T10:00:00",
    "end_time": "2026-12-15T11:00:00",
    "timezone": "Asia/Kolkata",
    "location": "Room 1",
}


async def count_rows() -> int:
    async with SqlContext() as ctx:
        return await ctx.session.scalar(select(func.count()).select_from(CalendarEvent))


async def test_create_event_saves_in_db_and_google(client, fake_google):
    response = await client.post("/events", json=EVENT)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["sync_status"] == "synced"
    assert body["start_time"] == "2026-12-15T10:00:00+05:30"

    google = fake_google.events[body["google_event_id"]]
    assert google["summary"] == "Sprint planning"
    assert google["start"] == {"dateTime": "2026-12-15T10:00:00+05:30", "timeZone": "Asia/Kolkata"}
    assert await count_rows() == 1


async def test_create_recurring_event_is_one_series_in_google(client, fake_google):
    payload = {**EVENT, "recurrence": {"frequency": "WEEKLY", "interval": 2, "count": 6}}
    body = (await client.post("/events", json=payload)).json()

    assert len(fake_google.events) == 1  # a single recurring event, not 6 separate ones
    assert fake_google.events[body["google_event_id"]]["recurrence"] == ["RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=6"]
    assert body["recurrence"] == {"frequency": "WEEKLY", "interval": 2, "end_date": None, "count": 6}


async def test_get_and_list_events_with_pagination(client):
    for i in range(3):
        await client.post(
            "/events",
            json={
                **EVENT,
                "title": f"Event {i}",
                "start_time": f"2026-12-1{i}T10:00:00",
                "end_time": f"2026-12-1{i}T11:00:00",
            },
        )
    page = (await client.get("/events", params={"page": 1, "per_page": 2})).json()
    assert page["total"] == 3 and len(page["items"]) == 2
    assert [e["title"] for e in page["items"]] == ["Event 0", "Event 1"]

    found = (await client.get("/events", params={"search": "Event 2"})).json()
    assert found["total"] == 1

    event_id = page["items"][0]["id"]
    assert (await client.get(f"/events/{event_id}")).json()["title"] == "Event 0"
    assert (await client.get("/events/00000000-0000-0000-0000-000000000000")).status_code == 404


async def test_update_event_updates_both_systems(client, fake_google):
    body = (await client.post("/events", json=EVENT)).json()
    response = await client.patch(f"/events/{body['id']}", json={"title": "Renamed", "location": None})
    assert response.status_code == 200
    assert response.json()["title"] == "Renamed"
    google = fake_google.events[body["google_event_id"]]
    assert google["summary"] == "Renamed" and google["location"] is None


async def test_update_recurring_series(client, fake_google):
    payload = {**EVENT, "recurrence": {"frequency": "DAILY", "interval": 1, "count": 5}}
    body = (await client.post("/events", json=payload)).json()
    await client.patch(f"/events/{body['id']}", json={"recurrence": {"frequency": "MONTHLY", "end_date": "2027-06-30"}})
    assert fake_google.events[body["google_event_id"]]["recurrence"] == ["RRULE:FREQ=MONTHLY;UNTIL=20270630T182959Z"]

    await client.patch(f"/events/{body['id']}", json={"recurrence": None})
    assert fake_google.events[body["google_event_id"]]["recurrence"] == []


async def test_delete_event_reflects_in_both_systems(client, fake_google):
    body = (await client.post("/events", json=EVENT)).json()
    assert (await client.delete(f"/events/{body['id']}")).status_code == 204
    assert fake_google.events[body["google_event_id"]]["status"] == "cancelled"
    assert (await client.get(f"/events/{body['id']}")).status_code == 404
    deleted = (await client.get("/events", params={"include_deleted": True})).json()["items"][0]
    assert deleted["is_deleted"] is True


async def test_validation_errors(client):
    assert (await client.post("/events", json={**EVENT, "end_time": "2026-12-15T09:00:00"})).status_code == 422
    assert (await client.post("/events", json={**EVENT, "unknown": 1})).status_code == 422
    bad_rec = {**EVENT, "recurrence": {"frequency": "DAILY", "count": 2, "end_date": "2027-01-01"}}
    assert (await client.post("/events", json=bad_rec)).status_code == 422
    assert (await client.patch("/events/00000000-0000-0000-0000-000000000000", json={"title": "x"})).status_code == 404


async def test_requires_connected_google_account(fake_google, clean_tables):
    import httpx

    from main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        response = await http.get("/events")
    assert response.status_code == 401
    assert response.json()["error_code"] == "GOOGLE_AUTH_REQUIRED"
