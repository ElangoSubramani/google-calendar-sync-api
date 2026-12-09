"""Runs inbound syncs in the background, coalescing bursts of webhook notifications.

Google often sends several notifications for one change. While a sync for an
account is running, further requests only set a "run again" flag, so we never
run concurrent syncs and never miss a change.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)


class SyncScheduler:
    def __init__(self, sync_fn: Callable[[uuid.UUID], Awaitable[object]]):
        self._sync_fn = sync_fn
        self._running: dict[uuid.UUID, asyncio.Task] = {}
        self._rerun: set[uuid.UUID] = set()

    def request_sync(self, account_id: uuid.UUID) -> None:
        task = self._running.get(account_id)
        if task is not None and not task.done():
            self._rerun.add(account_id)
            return
        self._running[account_id] = asyncio.create_task(self._run(account_id))

    async def _run(self, account_id: uuid.UUID) -> None:
        try:
            while True:
                self._rerun.discard(account_id)
                try:
                    await self._sync_fn(account_id)
                except Exception:
                    # The next webhook (or the next startup) retries; the sync token was not advanced.
                    logger.exception("Inbound sync failed for account %s", account_id)
                if account_id not in self._rerun:
                    break
        finally:
            self._running.pop(account_id, None)

    async def wait_idle(self) -> None:
        while self._running:
            await asyncio.gather(*self._running.values(), return_exceptions=True)

    async def shutdown(self) -> None:
        for task in self._running.values():
            task.cancel()
        await asyncio.gather(*self._running.values(), return_exceptions=True)
        self._running.clear()


def _sync(account_id: uuid.UUID):
    from app.services.client_factory import get_client_factory
    from app.services.inbound_sync_service import InboundSyncService

    return InboundSyncService(get_client_factory()).sync_account(account_id)


sync_scheduler = SyncScheduler(_sync)
