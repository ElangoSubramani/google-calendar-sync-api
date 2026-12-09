"""Stateless, signed OAuth `state` parameter: `<nonce>.<issued_at>.<hmac>`.

Protects the callback against CSRF without needing server-side storage.
"""

import hashlib
import hmac
import secrets
import time

from app.lib.custom_exceptions import OAuthStateError
from config import settings

STATE_MAX_AGE_SECONDS = 600


def _sign(payload: str) -> str:
    if not settings.OAUTH_STATE_SECRET:
        raise RuntimeError("OAUTH_STATE_SECRET is not configured.")
    return hmac.new(settings.OAUTH_STATE_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()


def create_state() -> str:
    payload = f"{secrets.token_urlsafe(16)}.{int(time.time())}"
    return f"{payload}.{_sign(payload)}"


def verify_state(state: str) -> None:
    try:
        nonce, issued_at, signature = state.split(".")
        issued_at_int = int(issued_at)
    except ValueError as ex:
        raise OAuthStateError("Malformed OAuth state.") from ex

    if not hmac.compare_digest(_sign(f"{nonce}.{issued_at}"), signature):
        raise OAuthStateError("Invalid OAuth state signature.")
    if time.time() - issued_at_int > STATE_MAX_AGE_SECONDS:
        raise OAuthStateError("OAuth state expired. Start the login again.")
