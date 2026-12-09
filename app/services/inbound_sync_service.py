"""Google -> PostgreSQL incremental synchronization.

Triggered automatically by Google push notifications (webhook) and once at startup.
Uses Google's `syncToken`: each run fetches only what changed since the previous run.

Idempotency / no duplicates:
  * rows are upserted on the unique key (account_id, calendar_id, google_event_id)
  * an item whose etag equals the stored etag is skipped (this also skips the echo
    of changes we just pushed ourselves -> no sync loop)
  * rows with a pending local change are not overwritten (local change is pushed next)
"""

import asyncio
import logging
import uuid
from collections import Counter, defaultdict

from sqlalchemy.ext.asyncio import AsyncSession

from app.db_layer import AccountRepo, EventRepo, SqlContext, SyncStateRepo
from app.lib.custom_exceptions import SyncTokenExpiredError
from app.lib.datetime_utils import parse_rfc3339, utc_now
from app.lib.google_calendar_client import GoogleCalendarClient
from app.lib.google_event_mapper import cancelled_occurrence_values, from_google
from app.models import EventStatus, SyncStatus
from app.services.client_factory import CalendarClientFactory

logger = logging.getLogger(__name__)

_sync_locks: defaultdict[uuid.UUID, asyncio.Lock] = defaultdict(asyncio.Lock)


class InboundSyncService:
    def __init__(self, client_factory: CalendarClientFactory):
        self.client_factory = client_factory

    async def sync_account(self, account_id: uuid.UUID) -> Counter:
        async with _sync_locks[account_id]:  # never two syncs for the same account at once
            async with SqlContext() as ctx:
                account = await AccountRepo(ctx.session).get(account_id)
                if account is None or not account.is_active:
                    return Counter()
                state = await SyncStateRepo(ctx.session).get_or_create(account.id, account.calendar_id)
                calendar_id, sync_token = account.calendar_id, state.sync_token

            client = self.client_factory(account_id)
            try:
                return await self._run(client, account_id, calendar_id, sync_token)
            except SyncTokenExpiredError:
                logger.warning("Sync token expired for account %s, running a full sync.", account_id)
                return await self._run(client, account_id, calendar_id, None)

    async def _run(self, client: GoogleCalendarClient, account_id, calendar_id: str, sync_token: str | None) -> Counter:
        full_sync = sync_token is None
        stats: Counter = Counter()
        seen_ids: set[str] = set()
        page_token = None

        while True:
            page = await client.list_events(calendar_id, sync_token=sync_token, page_token=page_token)
            calendar_tz = page.get("timeZone") or "UTC"
            # Series masters before their single-occurrence exceptions so the parent link resolves.
            items = sorted(page.get("items", []), key=lambda i: 1 if i.get("recurringEventId") else 0)

            async with SqlContext() as ctx:
                for item in items:
                    seen_ids.add(item["id"])
                    try:
                        async with ctx.session.begin_nested():  # one bad item must not block the rest
                            stats[await self._apply_item(ctx.session, item, account_id, calendar_id, calendar_tz)] += 1
                    except Exception:
                        stats["error"] += 1
                        logger.exception("Failed to apply Google event %s", item.get("id"))

            page_token = page.get("nextPageToken")
            if not page_token:
                next_sync_token = page.get("nextSyncToken")
                break

        async with SqlContext() as ctx:
            now = utc_now()
            if full_sync:
                stats["deleted_missing"] = await EventRepo(ctx.session).mark_missing_as_deleted(
                    account_id, calendar_id, seen_ids, now
                )
            state = await SyncStateRepo(ctx.session).get_or_create(account_id, calendar_id)
            state.sync_token = next_sync_token  # saved only after every page is stored
            if full_sync:
                state.last_full_sync_at = now
            state.last_incremental_sync_at = now

        logger.info(
            "%s sync finished for account %s: %s", "Full" if full_sync else "Incremental", account_id, dict(stats)
        )
        return stats

    async def _apply_item(
        self, session: AsyncSession, item: dict, account_id, calendar_id: str, calendar_tz: str
    ) -> str:
        repo = EventRepo(session)
        existing = await repo.get_by_google_id(account_id, calendar_id, item["id"])

        if existing is not None:
            if existing.sync_status != SyncStatus.SYNCED:
                return "skipped_local_pending"
            if existing.google_etag and existing.google_etag == item.get("etag"):
                return "unchanged"
            if (
                existing.google_updated_at
                and item.get("updated")
                and parse_rfc3339(item["updated"]) < existing.google_updated_at
            ):
                return "stale"

        now = utc_now()
        if item.get("status") == "cancelled":
            if existing is not None:
                if existing.is_deleted:
                    return "unchanged"
                existing.is_deleted, existing.deleted_at = True, now
                existing.status, existing.google_etag = EventStatus.CANCELLED, item.get("etag")
                if existing.recurrence_rules:
                    await repo.mark_series_children_deleted(account_id, calendar_id, existing.google_event_id, now)
                return "deleted"
            # A single occurrence removed from a series we know about.
            if item.get("recurringEventId") and item.get("originalStartTime"):
                parent = await repo.get_by_google_id(account_id, calendar_id, item["recurringEventId"])
                if parent is not None:
                    values = cancelled_occurrence_values(item, parent, account_id=account_id, calendar_id=calendar_id)
                    values.update(deleted_at=now, last_synced_at=now, sync_status=SyncStatus.SYNCED)
                    await repo.upsert_from_google(values)
                    return "occurrence_cancelled"
            return "ignored"

        parent_id = None
        if item.get("recurringEventId"):
            parent = await repo.get_by_google_id(account_id, calendar_id, item["recurringEventId"])
            parent_id = parent.id if parent else None

        values = from_google(
            item, account_id=account_id, calendar_id=calendar_id, calendar_tz=calendar_tz, parent_event_id=parent_id
        )
        values.update(sync_status=SyncStatus.SYNCED, last_synced_at=now)
        await repo.upsert_from_google(values)
        return "updated" if existing is not None else "created"
