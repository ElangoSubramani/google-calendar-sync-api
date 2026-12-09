"""Alembic: models and migrations stay in sync; upgrades are repeatable."""

import asyncio

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.ext.asyncio import create_async_engine

from app.lib.migrations import alembic_config
from app.models import Base
from config import settings


def test_models_match_migrations():
    """Equivalent of `alembic check`: no pending ORM changes without a migration."""

    async def diff():
        engine = create_async_engine(settings.database_url)
        async with engine.connect() as conn:
            result = await conn.run_sync(
                lambda c: compare_metadata(MigrationContext.configure(c, opts={"compare_type": True}), Base.metadata)
            )
        await engine.dispose()
        return result

    assert asyncio.run(diff()) == []


def test_upgrade_head_is_idempotent():
    command.upgrade(alembic_config(), "head")
