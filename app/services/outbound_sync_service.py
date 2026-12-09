"""DB -> Google: apply the pending change of one CalendarEvent row to Google Calendar."""

import logging
from datetime import timedelta

from app.lib.custom_exceptions import GoogleAlreadyExistsError, GoogleNotFoundError
from app.lib.datetime_utils import parse_rfc3339, utc_now
from app.lib.google_calendar_client import GoogleCalendarClient
from app.lib.google_event_mapper import to_google_body
from app.models import CalendarEvent, EventStatus, SyncStatus
from config import settings

logger = logging.getLogger(__name__)

MAX_RETRY_DELAY = timedelta(hours=1)


class OutboundSyncService:
    def __init__(self, client: GoogleCalendarClient):
        self.client = client

    async def push(self, event: CalendarEvent) -> None:
        """Raises GoogleUnavailableError (transient) or GoogleApiError (permanent) on failure."""
        if event.sync_status == SyncStatus.SYNCED:
            return

        if event.sync_status == SyncStatus.PENDING_DELETE:
            await self.client.delete_event(event.calendar_id, event.google_event_id)
            self.mark_synced(event)
            logger.info("Deleted event %s in Google", event.google_event_id)
            return

        if event.sync_status == SyncStatus.PENDING_CREATE:
            try:
                google_item = await self.client.insert_event(event.calendar_id, to_google_body(event, include_id=True))
            except GoogleAlreadyExistsError:
                # An earlier attempt reached Google but its response was lost: make Google match the DB.
                google_item = await self.client.patch_event(
                    event.calendar_id, event.google_event_id, to_google_body(event)
                )
            logger.info("Created event %s in Google", event.google_event_id)
        else:
            google_item = await self.client.patch_event(event.calendar_id, event.google_event_id, to_google_body(event))
            if google_item.get("status") == "cancelled":
                # Google accepts a PATCH on a deleted event (200 + status=cancelled) instead of 404.
                raise GoogleNotFoundError(f"Event {event.google_event_id} was deleted in Google Calendar.")
            logger.info("Updated event %s in Google", event.google_event_id)

        self.mark_synced(event, google_item)

    @staticmethod
    def mark_synced(event: CalendarEvent, google_item: dict | None = None) -> None:
        if google_item:
            # Storing Google's etag is what lets the inbound sync recognise this change as our own
            # and skip it (prevents a sync loop).
            event.google_etag = google_item.get("etag")
            event.google_ical_uid = google_item.get("iCalUID", event.google_ical_uid)
            if google_item.get("updated"):
                event.google_updated_at = parse_rfc3339(google_item["updated"])
            if google_item.get("status"):
                event.status = EventStatus(google_item["status"])
        event.sync_status = SyncStatus.SYNCED
        event.sync_attempts = 0
        event.next_retry_at = None
        event.last_sync_error = None
        event.last_synced_at = utc_now()

    @staticmethod
    def schedule_retry(event: CalendarEvent, error: Exception, *, give_up: bool = False) -> None:
        """Exponential backoff: base * 2^(attempt-1), capped at 1 hour."""
        event.sync_attempts = settings.RETRY_MAX_ATTEMPTS if give_up else event.sync_attempts + 1
        delay = timedelta(seconds=settings.RETRY_BASE_DELAY_SECONDS * 2 ** max(event.sync_attempts - 1, 0))
        event.next_retry_at = utc_now() + min(delay, MAX_RETRY_DELAY)
        event.last_sync_error = str(error)[:2000]
        logger.warning(
            "Sync of event %s to Google failed (attempt %s/%s): %s",
            event.id,
            event.sync_attempts,
            settings.RETRY_MAX_ATTEMPTS,
            error,
        )
