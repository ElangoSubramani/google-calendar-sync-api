"""Async engine, session factory and a transactional context manager."""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from config import settings

_engine_kwargs = {"pool_pre_ping": True}
if settings.DB_USE_NULL_POOL:
    _engine_kwargs["poolclass"] = NullPool
else:
    _engine_kwargs["pool_size"] = settings.DB_POOL_SIZE

engine = create_async_engine(settings.database_url, **_engine_kwargs)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


class SqlContext:
    """`async with SqlContext() as ctx:` -> commit on success, rollback on error, always close."""

    def __init__(self) -> None:
        self.session: AsyncSession = SessionLocal()

    async def __aenter__(self) -> "SqlContext":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        try:
            if exc_type is None:
                await self.session.commit()
            else:
                await self.session.rollback()
        finally:
            await self.session.close()


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request."""
    async with SqlContext() as ctx:
        yield ctx.session
