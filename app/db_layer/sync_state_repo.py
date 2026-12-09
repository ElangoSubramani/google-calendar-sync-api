import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CalendarSyncState


class SyncStateRepo:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_or_create(self, account_id: uuid.UUID, calendar_id: str) -> CalendarSyncState:
        # Idempotent create (safe under concurrency thanks to the unique constraint).
        await self.session.execute(
            insert(CalendarSyncState)
            .values(id=uuid.uuid4(), account_id=account_id, calendar_id=calendar_id)
            .on_conflict_do_nothing(index_elements=["account_id", "calendar_id"])
        )
        result = await self.session.execute(
            select(CalendarSyncState).where(
                CalendarSyncState.account_id == account_id,
                CalendarSyncState.calendar_id == calendar_id,
            )
        )
        return result.scalar_one()

    async def get_by_channel_id(self, channel_id: str) -> CalendarSyncState | None:
        result = await self.session.execute(
            select(CalendarSyncState).where(CalendarSyncState.channel_id == channel_id)
        )
        return result.scalar_one_or_none()

    async def channels_expiring_before(self, moment: datetime) -> list[CalendarSyncState]:
        result = await self.session.execute(
            select(CalendarSyncState).where(
                (CalendarSyncState.channel_expires_at.is_(None)) | (CalendarSyncState.channel_expires_at < moment)
            )
        )
        return list(result.scalars().all())
