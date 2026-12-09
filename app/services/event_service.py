"""REST API -> PostgreSQL + Google Calendar.

Each write runs in ONE database transaction that also calls Google:
  1. write the row (flush, not committed) with a PENDING_* sync status
  2. call Google Calendar
  3a. success            -> mark SYNCED, commit
  3b. transient failure  -> keep PENDING_*, commit; the retry worker pushes it later
  3c. permanent failure  -> rollback (DB unchanged), return the error to the client
"""

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.db_layer import EventRepo
from app.lib.custom_exceptions import (
    ConflictError,
    GoogleApiError,
    GoogleAuthRequiredError,
    GoogleNotFoundError,
    GoogleUnavailableError,
    InvalidDataException,
    RecordNotFoundError,
)
from app.lib.datetime_utils import get_zone, localize, utc_now
from app.lib.recurrence import build_rrule
from app.models import CalendarEvent, EventSource, EventStatus, GoogleAccount, SyncStatus
from app.schema_models import EventCreateRequest, EventListQuery, EventUpdateRequest
from app.services.client_factory import CalendarClientFactory
from app.services.google_auth_service import GoogleAuthService
from app.services.outbound_sync_service import OutboundSyncService

logger = logging.getLogger(__name__)


class EventService:
    def __init__(self, session: AsyncSession, client_factory: CalendarClientFactory):
        self.session = session
        self.repo = EventRepo(session)
        self.client_factory = client_factory

    async def _account(self) -> GoogleAccount:
        return await GoogleAuthService.get_active_account(self.session)

    async def _get_live_event(self, event_id: uuid.UUID, account: GoogleAccount, *, for_update=False) -> CalendarEvent:
        event = await self.repo.get(event_id, account.id, for_update=for_update)
        if event is None or event.is_deleted:
            raise RecordNotFoundError(f"Event {event_id} not found.")
        return event

    # ---------- Read ----------
    async def get_event(self, event_id: uuid.UUID) -> CalendarEvent:
        return await self._get_live_event(event_id, await self._account())

    async def list_events(self, query: EventListQuery) -> tuple[list[CalendarEvent], int]:
        account = await self._account()
        return await self.repo.list_events(account.id, query)

    # ---------- Create ----------
    async def create_event(self, request: EventCreateRequest) -> CalendarEvent:
        account = await self._account()
        event_id = uuid.uuid4()
        recurrence = request.recurrence.model_dump(mode="json") if request.recurrence else None

        event = CalendarEvent(
            id=event_id,
            account_id=account.id,
            calendar_id=account.calendar_id,
            # We choose the Google id (base32hex-compatible) -> idempotent inserts, no duplicates.
            google_event_id=event_id.hex,
            title=request.title,
            description=request.description,
            location=request.location,
            start_at=request.start_time,
            end_at=request.end_time,
            timezone=request.timezone,
            is_all_day=False,
            status=EventStatus.CONFIRMED,
            source=EventSource.API,
            recurrence=recurrence,
            recurrence_rules=build_rrule(recurrence, request.timezone) if recurrence else None,
            sync_status=SyncStatus.PENDING_CREATE,
            sync_attempts=0,
        )
        await self.repo.add(event)
        await self._push_and_commit(event)
        logger.info("Event %s created (sync_status=%s)", event.id, event.sync_status.value)
        return event

    # ---------- Update ----------
    async def update_event(self, event_id: uuid.UUID, request: EventUpdateRequest) -> CalendarEvent:
        account = await self._account()
        account_id = account.id
        event = await self._get_live_event(event_id, account, for_update=True)
        changes = request.model_dump(exclude_unset=True)

        tz_name = changes.get("timezone", event.timezone)
        start_at = localize(changes["start_time"], tz_name) if "start_time" in changes else event.start_at
        end_at = localize(changes["end_time"], tz_name) if "end_time" in changes else event.end_at
        if end_at <= start_at:
            raise InvalidDataException("`end_time` must be after `start_time`.")

        for field in ("title", "description", "location"):
            if field in changes:
                setattr(event, field, changes[field])
        if "start_time" in changes or "end_time" in changes:
            event.is_all_day = False
        event.start_at, event.end_at, event.timezone = start_at, end_at, tz_name

        if "recurrence" in changes:
            if event.recurring_event_id:
                raise InvalidDataException("A single occurrence of a series cannot have its own recurrence.")
            event.recurrence = request.recurrence.model_dump(mode="json") if request.recurrence else None
            event.recurrence_rules = build_rrule(event.recurrence, tz_name) if event.recurrence else None
        elif event.recurrence and ("timezone" in changes or "start_time" in changes):
            # UNTIL is expressed in UTC from the local end date -> rebuild when the zone changes.
            event.recurrence_rules = build_rrule(event.recurrence, tz_name)

        end_date = (event.recurrence or {}).get("end_date")
        if end_date and end_date < start_at.astimezone(get_zone(tz_name)).date().isoformat():
            raise InvalidDataException("`recurrence.end_date` must not be before the event start date.")

        if event.sync_status != SyncStatus.PENDING_CREATE:
            event.sync_status = SyncStatus.PENDING_UPDATE
        event.sync_attempts = 0
        event.next_retry_at = None
        await self.session.flush()

        try:
            await self._push_and_commit(event)
        except GoogleNotFoundError as ex:
            # Deleted directly in Google while we were editing it: Google wins, keep DB consistent.
            # (The rollback expired loaded objects, so use the plain ids captured earlier.)
            event = await self.repo.get(event_id, account_id)
            event.is_deleted, event.deleted_at, event.status = True, utc_now(), EventStatus.CANCELLED
            await self.session.commit()
            raise ConflictError("The event was deleted in Google Calendar; it has been marked as deleted.") from ex

        logger.info("Event %s updated (sync_status=%s)", event.id, event.sync_status.value)
        return event

    # ---------- Delete ----------
    async def delete_event(self, event_id: uuid.UUID) -> None:
        account = await self._account()
        event = await self._get_live_event(event_id, account, for_update=True)
        now = utc_now()
        event.is_deleted, event.deleted_at, event.status = True, now, EventStatus.CANCELLED
        event.sync_status = SyncStatus.PENDING_DELETE
        event.sync_attempts = 0
        event.next_retry_at = None
        if event.recurrence_rules:
            # Deleting a series also removes its modified/cancelled single occurrences.
            await self.repo.mark_series_children_deleted(account.id, event.calendar_id, event.google_event_id, now)
        await self.session.flush()
        await self._push_and_commit(event)
        logger.info("Event %s deleted (sync_status=%s)", event.id, event.sync_status.value)

    # ---------- Google push inside the transaction ----------
    async def _push_and_commit(self, event: CalendarEvent) -> None:
        client = self.client_factory(event.account_id)
        try:
            await OutboundSyncService(client).push(event)
        except GoogleUnavailableError as ex:
            OutboundSyncService.schedule_retry(event, ex)  # saved as pending; retry worker finishes it
        except (GoogleApiError, GoogleAuthRequiredError):
            await self.session.rollback()
            raise
        await self.session.commit()
