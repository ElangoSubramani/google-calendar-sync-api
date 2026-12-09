"""Google push-notification channels (events.watch) and webhook verification.

Google POSTs to /webhooks/google-calendar whenever the calendar changes. The
notification carries no event data, only headers identifying the channel, so
we verify the channel id + secret token and then run an incremental sync.
Channels expire (max ~7 days) and are renewed automatically before expiry.
"""

import hmac
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from app.db_layer import AccountRepo, SqlContext, SyncStateRepo
from app.lib.custom_exceptions import AppException, ForbiddenError, RecordNotFoundError
from app.lib.datetime_utils import utc_now
from app.services.client_factory import CalendarClientFactory
from config import settings

logger = logging.getLogger(__name__)


class WebhookChannelService:
    def __init__(self, client_factory: CalendarClientFactory):
        self.client_factory = client_factory

    async def ensure_channel(self, account_id: uuid.UUID, *, force: bool = False) -> bool:
        """Make sure an unexpired watch channel exists. Returns True if webhooks are active."""
        address = settings.webhook_url
        if not address or not address.startswith("https://"):
            logger.warning(
                "PUBLIC_BASE_URL is not an https URL; Google -> DB push sync is disabled. "
                "Expose the API (e.g. `ngrok http 8000`) and set PUBLIC_BASE_URL."
            )
            return False

        renew_before = utc_now() + timedelta(seconds=settings.WEBHOOK_RENEW_BEFORE_SECONDS)
        async with SqlContext() as ctx:
            account = await AccountRepo(ctx.session).get(account_id)
            if account is None or not account.is_active:
                return False
            state = await SyncStateRepo(ctx.session).get_or_create(account.id, account.calendar_id)
            if not force and state.channel_id and state.channel_expires_at and state.channel_expires_at > renew_before:
                return True
            calendar_id = account.calendar_id
            old_channel = (state.channel_id, state.channel_resource_id)

        client = self.client_factory(account_id)
        channel_id, channel_token = str(uuid.uuid4()), secrets.token_urlsafe(32)
        response = await client.watch_events(
            calendar_id,
            channel_id=channel_id,
            address=address,
            token=channel_token,
            ttl_seconds=settings.WEBHOOK_CHANNEL_TTL_SECONDS,
        )
        expires_at = (
            datetime.fromtimestamp(int(response["expiration"]) / 1000, tz=UTC)
            if response.get("expiration")
            else utc_now() + timedelta(seconds=settings.WEBHOOK_CHANNEL_TTL_SECONDS)
        )

        async with SqlContext() as ctx:
            state = await SyncStateRepo(ctx.session).get_or_create(account_id, calendar_id)
            state.channel_id = channel_id
            state.channel_token = channel_token
            state.channel_resource_id = response.get("resourceId")
            state.channel_expires_at = expires_at
            state.last_message_number = None
        logger.info("Webhook channel %s active for account %s until %s", channel_id, account_id, expires_at)

        if old_channel[0] and old_channel[1]:
            try:
                await client.stop_channel(*old_channel)
            except AppException as ex:
                logger.warning("Could not stop old channel %s: %s", old_channel[0], ex)
        return True

    @staticmethod
    async def verify_notification(
        channel_id: str, channel_token: str | None, resource_id: str | None, message_number: int | None
    ) -> uuid.UUID:
        """Validate a webhook call and return the account it belongs to."""
        async with SqlContext() as ctx:
            state = await SyncStateRepo(ctx.session).get_by_channel_id(channel_id)
            if state is None:
                raise RecordNotFoundError("Unknown notification channel.")
            if (
                not channel_token
                or not state.channel_token
                or not hmac.compare_digest(channel_token, state.channel_token)
            ):
                raise ForbiddenError("Invalid channel token.")
            if resource_id and state.channel_resource_id and resource_id != state.channel_resource_id:
                raise ForbiddenError("Resource id does not match the channel.")
            if message_number is not None:
                state.last_message_number = max(message_number, state.last_message_number or 0)
            return state.account_id
