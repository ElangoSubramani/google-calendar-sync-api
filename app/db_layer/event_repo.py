import uuid
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CalendarEvent, EventSource, SyncStatus
from app.schema_models.event import EventListQuery

# Columns that must never be overwritten when Google data is upserted on an existing row.
_IMMUTABLE_ON_UPSERT = {"id", "account_id", "calendar_id", "google_event_id", "source", "created_at"}


class EventRepo:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get(
        self, event_id: uuid.UUID, account_id: uuid.UUID, *, for_update: bool = False
    ) -> CalendarEvent | None:
        query = select(CalendarEvent).where(CalendarEvent.id == event_id, CalendarEvent.account_id == account_id)
        if for_update:
            query = query.with_for_update()
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def get_by_google_id(
        self, account_id: uuid.UUID, calendar_id: str, google_event_id: str
    ) -> CalendarEvent | None:
        result = await self.session.execute(
            select(CalendarEvent).where(
                CalendarEvent.account_id == account_id,
                CalendarEvent.calendar_id == calendar_id,
                CalendarEvent.google_event_id == google_event_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_events(self, account_id: uuid.UUID, query: EventListQuery) -> tuple[list[CalendarEvent], int]:
        stmt = select(CalendarEvent).where(CalendarEvent.account_id == account_id)
        if not query.include_deleted:
            stmt = stmt.where(CalendarEvent.is_deleted.is_(False))
        if query.start_from:
            stmt = stmt.where(CalendarEvent.end_at >= query.start_from)
        if query.start_to:
            stmt = stmt.where(CalendarEvent.start_at <= query.start_to)
        if query.search:
            pattern = f"%{query.search}%"
            stmt = stmt.where(or_(CalendarEvent.title.ilike(pattern), CalendarEvent.description.ilike(pattern)))
        if query.recurring is True:
            stmt = stmt.where(CalendarEvent.recurrence_rules.is_not(None))
        elif query.recurring is False:
            stmt = stmt.where(CalendarEvent.recurrence_rules.is_(None))

        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        stmt = (
            stmt.order_by(CalendarEvent.start_at, CalendarEvent.id)
            .offset((query.page - 1) * query.per_page)
            .limit(query.per_page)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all()), int(total or 0)

    async def add(self, event: CalendarEvent) -> CalendarEvent:
        self.session.add(event)
        await self.session.flush()
        return event

    async def upsert_from_google(self, values: dict) -> CalendarEvent:
        """Insert or update by (account_id, calendar_id, google_event_id).

        This is the de-duplication guarantee for inbound sync: processing the
        same Google payload any number of times yields exactly one row.
        """
        values = {"id": uuid.uuid4(), "source": EventSource.GOOGLE, **values}
        stmt = insert(CalendarEvent).values(**values)
        update_cols = {k: stmt.excluded[k] for k in values if k not in _IMMUTABLE_ON_UPSERT}
        update_cols["updated_at"] = func.now()
        stmt = stmt.on_conflict_do_update(
            index_elements=["account_id", "calendar_id", "google_event_id"], set_=update_cols
        ).returning(CalendarEvent.id)
        event_id = (await self.session.execute(stmt)).scalar_one()
        return await self.session.get(CalendarEvent, event_id, populate_existing=True)

    async def mark_series_children_deleted(
        self, account_id: uuid.UUID, calendar_id: str, recurring_google_id: str, deleted_at: datetime
    ) -> None:
        await self.session.execute(
            update(CalendarEvent)
            .where(
                CalendarEvent.account_id == account_id,
                CalendarEvent.calendar_id == calendar_id,
                CalendarEvent.recurring_event_id == recurring_google_id,
                CalendarEvent.is_deleted.is_(False),
            )
            .values(is_deleted=True, deleted_at=deleted_at, sync_status=SyncStatus.SYNCED)
        )

    async def mark_missing_as_deleted(
        self, account_id: uuid.UUID, calendar_id: str, seen_google_ids: Iterable[str], deleted_at: datetime
    ) -> int:
        """After a full sync: rows Google no longer knows about are soft-deleted (only already-synced rows)."""
        result = await self.session.execute(
            update(CalendarEvent)
            .where(
                CalendarEvent.account_id == account_id,
                CalendarEvent.calendar_id == calendar_id,
                CalendarEvent.is_deleted.is_(False),
                CalendarEvent.sync_status == SyncStatus.SYNCED,
                CalendarEvent.google_event_id.not_in(list(seen_google_ids)),
            )
            .values(is_deleted=True, deleted_at=deleted_at)
        )
        return result.rowcount or 0

    async def due_for_retry(self, now: datetime, max_attempts: int, limit: int = 50) -> list[CalendarEvent]:
        """Rows waiting to be pushed to Google. SKIP LOCKED lets several workers run safely."""
        result = await self.session.execute(
            select(CalendarEvent)
            .where(
                CalendarEvent.sync_status != SyncStatus.SYNCED,
                CalendarEvent.sync_attempts < max_attempts,
                or_(CalendarEvent.next_retry_at.is_(None), CalendarEvent.next_retry_at <= now),
            )
            .order_by(CalendarEvent.next_retry_at.nulls_first())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list(result.scalars().all())
