"""Google OAuth 2.0: connect an account, store tokens encrypted, refresh expired access tokens."""

import asyncio
import logging
import uuid
from collections import defaultdict
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.db_layer import AccountRepo, SqlContext
from app.lib import google_oauth
from app.lib.crypto import decrypt, encrypt
from app.lib.custom_exceptions import ConfigurationError, GoogleAuthRequiredError
from app.lib.datetime_utils import utc_now
from app.lib.http_client import get_http_client
from app.lib.oauth_state import create_state, verify_state
from app.models import GoogleAccount
from config import settings

logger = logging.getLogger(__name__)

# Refresh a little before the real expiry to avoid using a token that dies mid-request.
EXPIRY_LEEWAY = timedelta(seconds=60)
# One refresh at a time per account (concurrent requests share the new token).
_refresh_locks: defaultdict[uuid.UUID, asyncio.Lock] = defaultdict(asyncio.Lock)


class GoogleAuthService:
    @staticmethod
    def authorization_url() -> str:
        if not settings.GOOGLE_CLIENT_ID or not settings.GOOGLE_CLIENT_SECRET:
            raise ConfigurationError("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET are not configured.")
        return google_oauth.build_authorization_url(create_state())

    @staticmethod
    async def complete_authorization(session: AsyncSession, code: str, state: str) -> GoogleAccount:
        verify_state(state)
        http = get_http_client()
        tokens = await google_oauth.exchange_code(http, code)
        user_info = await google_oauth.fetch_user_info(http, tokens["access_token"])
        email = user_info["email"]

        repo = AccountRepo(session)
        account = await repo.get_by_email(email)
        if account is None:
            account = GoogleAccount(email=email, calendar_id=settings.GOOGLE_CALENDAR_ID)
            logger.info("Connecting new Google account %s", email)
        else:
            logger.info("Re-connecting Google account %s", email)

        account.google_subject = user_info.get("sub")
        account.access_token_encrypted = encrypt(tokens["access_token"])
        if tokens.get("refresh_token"):
            account.refresh_token_encrypted = encrypt(tokens["refresh_token"])
        account.token_expires_at = utc_now() + timedelta(seconds=int(tokens.get("expires_in", 3600)))
        account.scopes = tokens.get("scope", "")
        account.is_active = True
        account.updated_at = utc_now()  # most recently connected account becomes the active one
        await repo.add(account)
        await session.commit()
        return account

    @staticmethod
    async def get_active_account(session: AsyncSession) -> GoogleAccount:
        account = await AccountRepo(session).get_active()
        if account is None:
            raise GoogleAuthRequiredError("No Google account connected. Open /auth/google/login first.")
        return account

    @staticmethod
    async def get_access_token(account_id: uuid.UUID, force_refresh: bool = False) -> str:
        """Valid access token for the account, refreshing it with the refresh token when expired."""
        revoked = False
        async with _refresh_locks[account_id]:
            async with SqlContext() as ctx:
                account = await AccountRepo(ctx.session).get(account_id)
                if account is None or not account.is_active:
                    raise GoogleAuthRequiredError("Google account is not connected. Open /auth/google/login.")

                if not force_refresh and account.token_expires_at > utc_now() + EXPIRY_LEEWAY:
                    return decrypt(account.access_token_encrypted)

                if not account.refresh_token_encrypted:
                    raise GoogleAuthRequiredError("No refresh token stored. Open /auth/google/login again.")

                try:
                    tokens = await google_oauth.refresh_access_token(
                        get_http_client(), decrypt(account.refresh_token_encrypted)
                    )
                except GoogleAuthRequiredError:
                    account.is_active = False  # refresh token revoked -> require re-consent
                    revoked = True
                else:
                    account.access_token_encrypted = encrypt(tokens["access_token"])
                    if tokens.get("refresh_token"):
                        account.refresh_token_encrypted = encrypt(tokens["refresh_token"])
                    account.token_expires_at = utc_now() + timedelta(seconds=int(tokens.get("expires_in", 3600)))
                    logger.info("Refreshed Google access token for %s", account.email)
                    return tokens["access_token"]

        if revoked:
            raise GoogleAuthRequiredError("Google access was revoked or expired. Open /auth/google/login again.")
        raise GoogleAuthRequiredError()  # unreachable
