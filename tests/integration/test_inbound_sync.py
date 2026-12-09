"""Google Calendar -> PostgreSQL (webhook-triggered incremental sync)."""

from sqlalchemy import func, select

from app.db_layer import SqlContext, SyncStateRepo
from app.models import CalendarEvent
from app.services.client_factory import get_client_factory
from app.services.inbound_sync_service import InboundSyncService
from app.services.sync_scheduler import sync_scheduler
from tests.fake_google import google_timed


async def sync(account):
    return await InboundSyncService(get_client_factory()).sync_account(account.id)


async def db_event(google_id: str) -> CalendarEvent | None:
    async with SqlContext() as ctx:
        return (
            await ctx.session.execute(select(CalendarEvent).where(CalendarEvent.google_event_id == google_id))
        ).scalar_one_or_none()


async def row_count() -> int:
    async with SqlContext() as ctx:
        return await ctx.session.scalar(select(func.count()).select_from(CalendarEvent))


async def test_event_created_in_google_appears_in_db(account, fake_google):
    fake_google.ui_create(
        "gcal1", summary="Dentist", **google_timed("2026-12-20T09:00:00+05:30", "2026-12-20T10:00:00+05:30")
    )
    await sync(account)
    event = await db_event("gcal1")
    assert event.title == "Dentist" and event.source.value == "google" and event.timezone == "Asia/Kolkata"


async def test_update_and_delete_in_google_are_reflected(account, fake_google):
    fake_google.ui_create(
        "gcal1", summary="Dentist", **google_timed("2026-12-20T09:00:00+05:30", "2026-12-20T10:00:00+05:30")
    )
    await sync(account)

    fake_google.ui_update(
        "gcal1", summary="Dentist (moved)", **google_timed("2026-12-21T09:00:00+05:30", "2026-12-21T10:00:00+05:30")
    )
    await sync(account)
    event = await db_event("gcal1")
    assert event.title == "Dentist (moved)" and event.start_at.day == 21

    fake_google.ui_delete("gcal1")
    stats = await sync(account)
    assert stats["deleted"] == 1
    assert (await db_event("gcal1")).is_deleted is True


async def test_processing_same_data_multiple_times_creates_no_duplicates(account, fake_google):
    fake_google.ui_create("gcal1", summary="A", **google_timed("2026-12-20T09:00:00Z", "2026-12-20T10:00:00Z", "UTC"))
    for _ in range(3):
        await sync(account)
        # Force re-delivery of the same changes by resetting the sync token.
        async with SqlContext() as ctx:
            (await SyncStateRepo(ctx.session).get_or_create(account.id, "primary")).sync_token = None
    await sync(account)
    assert await row_count() == 1


async def test_own_api_changes_do_not_loop(client, account, fake_google):
    body = (
        await client.post(
            "/events",
            json={
                "title": "Mine",
                "start_time": "2026-12-15T10:00:00",
                "end_time": "2026-12-15T11:00:00",
                "timezone": "UTC",
            },
        )
    ).json()
    writes_before = [c for c in fake_google.calls if c in ("insert", "patch", "delete")]
    stats = await sync(account)  # the webhook echo of our own insert
    assert stats["unchanged"] == 1
    assert [c for c in fake_google.calls if c in ("insert", "patch", "delete")] == writes_before  # nothing written back
    assert (await db_event(body["google_event_id"])).source.value == "api"
    assert await row_count() == 1


async def test_recurring_series_changes_are_synced(account, fake_google):
    fake_google.ui_create(
        "series1",
        summary="Standup",
        recurrence=["RRULE:FREQ=DAILY;COUNT=10"],
        **google_timed("2026-12-14T09:30:00+05:30", "2026-12-14T09:45:00+05:30"),
    )
    await sync(account)
    series = await db_event("series1")
    assert series.recurrence == {"frequency": "DAILY", "interval": 1, "count": 10}

    fake_google.ui_update("series1", recurrence=["RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=4"])
    # One occurrence modified and one cancelled directly in Google
    fake_google.ui_create(
        "series1_20261215T040000Z",
        summary="Standup (late)",
        recurringEventId="series1",
        originalStartTime={"dateTime": "2026-12-15T09:30:00+05:30"},
        **google_timed("2026-12-15T11:00:00+05:30", "2026-12-15T11:15:00+05:30"),
    )
    fake_google.events["series1_20261216T040000Z"] = {
        "id": "series1_20261216T040000Z",
        "status": "cancelled",
        "recurringEventId": "series1",
        "originalStartTime": {"dateTime": "2026-12-16T09:30:00+05:30"},
    }
    fake_google._tick("series1_20261216T040000Z")
    stats = await sync(account)

    assert (await db_event("series1")).recurrence == {"frequency": "WEEKLY", "interval": 2, "count": 4}
    moved = await db_event("series1_20261215T040000Z")
    assert moved.parent_event_id == series.id and moved.title == "Standup (late)"
    assert (await db_event("series1_20261216T040000Z")).is_deleted is True
    assert stats["occurrence_cancelled"] == 1

    fake_google.ui_delete("series1")
    await sync(account)
    assert (await db_event("series1")).is_deleted is True
    assert (await db_event("series1_20261215T040000Z")).is_deleted is True


async def test_all_day_event_from_google(account, fake_google):
    fake_google.ui_create("allday", summary="Holiday", start={"date": "2026-12-25"}, end={"date": "2026-12-26"})
    await sync(account)
    event = await db_event("allday")
    assert event.is_all_day and event.timezone == "UTC"


async def test_expired_sync_token_triggers_full_resync(account, fake_google):
    fake_google.ui_create("gcal1", summary="A", **google_timed("2026-12-20T09:00:00Z", "2026-12-20T10:00:00Z", "UTC"))
    await sync(account)
    async with SqlContext() as ctx:
        token = (await SyncStateRepo(ctx.session).get_or_create(account.id, "primary")).sync_token
    fake_google.expired_tokens.add(token)
    fake_google.ui_create("gcal2", summary="B", **google_timed("2026-12-21T09:00:00Z", "2026-12-21T10:00:00Z", "UTC"))
    await sync(account)
    assert await db_event("gcal2") is not None and await row_count() == 2


async def test_webhook_notification_triggers_sync(client, account, fake_google):
    from app.services.webhook_channel_service import WebhookChannelService

    assert await WebhookChannelService(get_client_factory()).ensure_channel(account.id)
    channel_id, channel = next(iter(fake_google.channels.items()))
    assert channel["address"] == "https://example.test/webhooks/google-calendar"

    fake_google.ui_create(
        "gcal1", summary="From webhook", **google_timed("2026-12-20T09:00:00Z", "2026-12-20T10:00:00Z", "UTC")
    )
    headers = {
        "X-Goog-Channel-ID": channel_id,
        "X-Goog-Channel-Token": channel["token"],
        "X-Goog-Resource-ID": f"res-{channel_id}",
        "X-Goog-Resource-State": "exists",
        "X-Goog-Message-Number": "2",
    }
    assert (await client.post("/webhooks/google-calendar", headers=headers)).status_code == 200
    await sync_scheduler.wait_idle()
    assert (await db_event("gcal1")).title == "From webhook"

    bad = {**headers, "X-Goog-Channel-Token": "wrong"}
    assert (await client.post("/webhooks/google-calendar", headers=bad)).status_code == 403
