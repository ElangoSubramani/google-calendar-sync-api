import asyncio
import os
from datetime import timedelta

from cryptography.fernet import Fernet

# Must be set before any application module (config.py) is imported.
os.environ.update(
    DB_NAME=os.environ.get("TEST_DB_NAME", "calendar_sync_test"),
    DB_USE_NULL_POOL="true",
    RUN_MIGRATIONS_ON_STARTUP="false",
    RETRY_WORKER_ENABLED="false",
    PUBLIC_BASE_URL="https://example.test",
    OAUTH_STATE_SECRET="test-state-secret",
    TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    GOOGLE_CLIENT_ID="test-client",
    GOOGLE_CLIENT_SECRET="test-secret",
    GOOGLE_HTTP_MAX_RETRIES="2",
    GOOGLE_HTTP_BACKOFF_SECONDS="0",
    RETRY_BASE_DELAY_SECONDS="0",
)

import asyncpg  # noqa: E402
import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.db_layer import SqlContext  # noqa: E402
from app.lib.crypto import encrypt  # noqa: E402
from app.lib.datetime_utils import utc_now  # noqa: E402
from app.lib.migrations import run_migrations  # noqa: E402
from app.models import GoogleAccount  # noqa: E402
from app.services.client_factory import set_client_factory  # noqa: E402
from config import settings  # noqa: E402
from tests.fake_google import FakeGoogleCalendar  # noqa: E402


async def _create_test_database() -> None:
    conn = await asyncpg.connect(
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        user=settings.DB_USER,
        password=settings.DB_PASSWORD,
        database="postgres",
    )
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", settings.DB_NAME)
        if not exists:
            await conn.execute(f'CREATE DATABASE "{settings.DB_NAME}"')
    finally:
        await conn.close()


@pytest.fixture(scope="session", autouse=True)
def database():
    asyncio.run(_create_test_database())
    run_migrations()  # empty database -> schema created purely by Alembic migrations


@pytest.fixture(autouse=True)
async def clean_tables(database):
    async with SqlContext() as ctx:
        await ctx.session.execute(text("TRUNCATE calendar_events, calendar_sync_states, google_accounts CASCADE"))


@pytest.fixture
def fake_google():
    fake = FakeGoogleCalendar()
    set_client_factory(lambda _account_id: fake)
    yield fake
    set_client_factory(None)


@pytest.fixture
async def account(clean_tables):
    async with SqlContext() as ctx:
        acc = GoogleAccount(
            email="tester@example.com",
            access_token_encrypted=encrypt("access-token"),
            refresh_token_encrypted=encrypt("refresh-token"),
            token_expires_at=utc_now() + timedelta(hours=1),
            scopes="calendar.events",
            calendar_id="primary",
        )
        ctx.session.add(acc)
    return acc


@pytest.fixture
async def client(fake_google, account):
    from main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
