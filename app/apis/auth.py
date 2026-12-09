import logging

from fastapi import APIRouter, Depends, Query
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.db_layer import AccountRepo, SyncStateRepo, get_db_session
from app.lib.custom_exceptions import OAuthStateError
from app.schema_models import GoogleAccountResponse, GoogleConnectionStatus, GoogleLoginUrlResponse
from app.services.client_factory import get_client_factory
from app.services.google_auth_service import GoogleAuthService
from app.services.sync_scheduler import sync_scheduler
from app.services.webhook_channel_service import WebhookChannelService

logger = logging.getLogger(__name__)
auth_router = APIRouter(tags=["Google OAuth 2.0"])


@auth_router.get(
    "/login",
    status_code=307,
    responses={307: {"description": "Redirect to Google"}, 200: {"model": GoogleLoginUrlResponse}},
)
async def google_login(
    response_mode: str = Query(
        "redirect",
        pattern="^(redirect|json)$",
        description="`redirect` (browser) or `json` (API clients such as Bruno/Postman).",
    ),
):
    """Start Google OAuth 2.0.

    - Browser: redirects to the Google consent screen.
    - `?response_mode=json`: returns the consent URL so an API client can open it in a browser.
    """
    url = GoogleAuthService.authorization_url()
    if response_mode == "json":
        return GoogleLoginUrlResponse(
            authorization_url=url, message="Open authorization_url in a browser and approve access."
        )
    return RedirectResponse(url)


@auth_router.get("/status", response_model=GoogleConnectionStatus, status_code=200)
async def google_status(session: AsyncSession = Depends(get_db_session)):
    """Which Google account is connected, and the state of the webhook channel and sync."""
    account = await AccountRepo(session).get_active()
    if account is None:
        return GoogleConnectionStatus(connected=False, message="No Google account connected. Call /auth/google/login.")
    state = await SyncStateRepo(session).get_or_create(account.id, account.calendar_id)
    return GoogleConnectionStatus(
        connected=True,
        email=account.email,
        calendar_id=account.calendar_id,
        access_token_expires_at=account.token_expires_at,
        webhook_active=bool(state.channel_id),
        webhook_expires_at=state.channel_expires_at,
        last_full_sync_at=state.last_full_sync_at,
        last_incremental_sync_at=state.last_incremental_sync_at,
        message="Google Calendar connected.",
    )


@auth_router.get("/callback", response_model=GoogleAccountResponse)
async def google_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    session: AsyncSession = Depends(get_db_session),
):
    """OAuth redirect target. Stores the tokens, starts the webhook channel and the initial full sync."""
    if error:
        raise OAuthStateError(f"Google authorization was not granted: {error}")
    if not code or not state:
        raise OAuthStateError("Missing `code` or `state` query parameter.")

    account = await GoogleAuthService.complete_authorization(session, code, state)

    try:
        webhook_enabled = await WebhookChannelService(get_client_factory()).ensure_channel(account.id, force=True)
    except Exception:
        logger.exception("Could not register the Google webhook channel")
        webhook_enabled = False
    sync_scheduler.request_sync(account.id)  # initial full import of existing Google events

    return GoogleAccountResponse(
        account_id=account.id,
        email=account.email,
        calendar_id=account.calendar_id,
        webhook_enabled=webhook_enabled,
        message="Google Calendar connected. Initial synchronization started.",
    )
