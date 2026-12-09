import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import GoogleAccount


class AccountRepo:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get(self, account_id: uuid.UUID) -> GoogleAccount | None:
        return await self.session.get(GoogleAccount, account_id)

    async def get_by_email(self, email: str) -> GoogleAccount | None:
        result = await self.session.execute(select(GoogleAccount).where(GoogleAccount.email == email))
        return result.scalar_one_or_none()

    async def get_active(self) -> GoogleAccount | None:
        """The connected account used by the REST API (most recently connected)."""
        result = await self.session.execute(
            select(GoogleAccount)
            .where(GoogleAccount.is_active.is_(True))
            .order_by(GoogleAccount.updated_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def list_active(self) -> list[GoogleAccount]:
        result = await self.session.execute(select(GoogleAccount).where(GoogleAccount.is_active.is_(True)))
        return list(result.scalars().all())

    async def add(self, account: GoogleAccount) -> GoogleAccount:
        self.session.add(account)
        await self.session.flush()
        return account
