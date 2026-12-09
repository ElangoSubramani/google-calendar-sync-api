"""Long-running tasks started with the application (FastAPI lifespan)."""

import asyncio
import logging

from app.db_layer import AccountRepo, SqlContext
from app.services.client_factory import get_client_factory
from app.services.retry_service import retry_pending_events
from app.services.sync_scheduler import sync_scheduler
from app.services.webhook_channel_service import WebhookChannelService
from config import settings

logger = logging.getLogger(__name__)


class BackgroundJobs:
    def __init__(self) -> None:
        self._tasks: list[asyncio.Task] = []

    def start(self) -> None:
        self._tasks.append(asyncio.create_task(self._on_startup(), name="startup-sync"))
        self._tasks.append(asyncio.create_task(self._channel_renewal_loop(), name="channel-renewal"))
        if settings.RETRY_WORKER_ENABLED:
            self._tasks.append(asyncio.create_task(self._retry_loop(), name="retry-worker"))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await sync_scheduler.shutdown()

    @staticmethod
    async def _active_account_ids():
        async with SqlContext() as ctx:
            return [account.id for account in await AccountRepo(ctx.session).list_active()]

    async def _on_startup(self) -> None:
        """After a restart: make sure the webhook channel is alive and catch up on missed changes."""
        for account_id in await self._active_account_ids():
            await self._ensure_channel(account_id)
            sync_scheduler.request_sync(account_id)

    async def _channel_renewal_loop(self) -> None:
        while True:
            await asyncio.sleep(settings.CHANNEL_RENEW_CHECK_INTERVAL_SECONDS)
            for account_id in await self._active_account_ids():
                await self._ensure_channel(account_id)

    @staticmethod
    async def _ensure_channel(account_id) -> None:
        try:
            await WebhookChannelService(get_client_factory()).ensure_channel(account_id)
        except Exception:
            logger.exception("Could not create/renew webhook channel for account %s", account_id)

    @staticmethod
    async def _retry_loop() -> None:
        while True:
            await asyncio.sleep(settings.RETRY_WORKER_INTERVAL_SECONDS)
            try:
                await retry_pending_events(get_client_factory())
            except Exception:
                logger.exception("Retry worker iteration failed")


background_jobs = BackgroundJobs()
