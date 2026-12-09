"""Retry worker: pushes rows whose DB -> Google sync failed transiently."""

import logging

from app.db_layer import EventRepo, SqlContext
from app.lib.custom_exceptions import (
    GoogleApiError,
    GoogleAuthRequiredError,
    GoogleNotFoundError,
    GoogleUnavailableError,
)
from app.lib.datetime_utils import utc_now
from app.models import EventStatus
from app.services.client_factory import CalendarClientFactory
from app.services.outbound_sync_service import OutboundSyncService
from config import settings

logger = logging.getLogger(__name__)


async def retry_pending_events(client_factory: CalendarClientFactory) -> int:
    async with SqlContext() as ctx:
        events = await EventRepo(ctx.session).due_for_retry(utc_now(), settings.RETRY_MAX_ATTEMPTS)
        for event in events:
            try:
                await OutboundSyncService(client_factory(event.account_id)).push(event)
                logger.info("Retry succeeded for event %s", event.id)
            except GoogleNotFoundError:
                # Updated locally but deleted in Google meanwhile -> accept the deletion.
                event.is_deleted, event.deleted_at, event.status = True, utc_now(), EventStatus.CANCELLED
                OutboundSyncService.mark_synced(event)
            except (GoogleUnavailableError, GoogleAuthRequiredError) as ex:
                OutboundSyncService.schedule_retry(event, ex)
            except GoogleApiError as ex:
                OutboundSyncService.schedule_retry(event, ex, give_up=True)  # permanent: stop retrying
        return len(events)
