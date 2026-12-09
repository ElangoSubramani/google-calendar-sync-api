"""Google OAuth 2.0 (Authorization Code flow, offline access) over plain HTTPS."""
import logging
from urllib.parse import urlencode

import httpx

from config import settings
from app.lib.custom_exceptions import GoogleAuthRequiredError, GoogleUnavailableError

logger = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"


def build_authorization_url(state: str) -> str:
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(settings.google_scopes),
        "access_type": "offline",   # ask for a refresh token
        "prompt": "consent",        # always return a refresh token, even on re-consent
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{AUTH_URL}?{urlencode(params)}"


async def _token_request(http: httpx.AsyncClient, data: dict) -> dict:
    data = {"client_id": settings.GOOGLE_CLIENT_ID, "client_secret": settings.GOOGLE_CLIENT_SECRET, **data}
    try:
        response = await http.post(TOKEN_URL, data=data)
    except httpx.TransportError as ex:
        raise GoogleUnavailableError(f"Could not reach Google OAuth server: {ex}") from ex

    if response.status_code >= 500:
        raise GoogleUnavailableError(f"Google OAuth server error ({response.status_code}).")
    body = response.json()
    if response.status_code != 200:
        # invalid_grant = code/refresh token revoked or expired -> user must log in again.
        logger.warning("Google token endpoint error: %s", body.get("error"))
        raise GoogleAuthRequiredError(
            f"Google OAuth failed ({body.get('error')}). Connect again via /auth/google/login."
        )
    return body


async def exchange_code(http: httpx.AsyncClient, code: str) -> dict:
    return await _token_request(
        http, {"code": code, "grant_type": "authorization_code", "redirect_uri": settings.GOOGLE_REDIRECT_URI}
    )


async def refresh_access_token(http: httpx.AsyncClient, refresh_token: str) -> dict:
    return await _token_request(http, {"refresh_token": refresh_token, "grant_type": "refresh_token"})


async def fetch_user_info(http: httpx.AsyncClient, access_token: str) -> dict:
    response = await http.get(USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"})
    if response.status_code != 200:
        raise GoogleAuthRequiredError("Could not read the Google account e-mail. Check the OAuth scopes.")
    return response.json()
