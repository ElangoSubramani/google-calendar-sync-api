import logging

from fastapi import APIRouter, Header, Response, status

from app.services.sync_scheduler import sync_scheduler
from app.services.webhook_channel_service import WebhookChannelService

logger = logging.getLogger(__name__)
webhooks_router = APIRouter(tags=["Webhooks"])


@webhooks_router.post("/google-calendar", status_code=status.HTTP_200_OK)
async def google_calendar_notification(
    x_goog_channel_id: str = Header(...),
    x_goog_resource_state: str = Header(...),
    x_goog_channel_token: str | None = Header(None),
    x_goog_resource_id: str | None = Header(None),
    x_goog_message_number: int | None = Header(None),
):
    """Google Calendar push notification receiver (called by Google, not by users).

    Responds immediately; the incremental sync runs in the background.
    """
    account_id = await WebhookChannelService.verify_notification(
        x_goog_channel_id, x_goog_channel_token, x_goog_resource_id, x_goog_message_number
    )
    logger.info(
        "Google notification: channel=%s state=%s msg=%s",
        x_goog_channel_id,
        x_goog_resource_state,
        x_goog_message_number,
    )
    if x_goog_resource_state != "sync":  # "sync" is only the handshake sent when a channel is created
        sync_scheduler.request_sync(account_id)
    return Response(status_code=status.HTTP_200_OK)
