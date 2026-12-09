"""Async client for the Google Calendar REST API v3.

- Non-blocking (httpx.AsyncClient), safe to call inside async endpoints.
- Retries transient failures (network errors, 429, 5xx, rate-limit 403) with exponential backoff.
- On 401 refreshes the OAuth access token once and replays the request (token expiration).
"""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from urllib.parse import quote

import httpx

from app.lib.custom_exceptions import (
    GoogleAlreadyExistsError,
    GoogleApiError,
    GoogleNotFoundError,
    GoogleUnavailableError,
    SyncTokenExpiredError,
)
from config import settings

logger = logging.getLogger(__name__)

BASE_URL = "https://www.googleapis.com/calendar/v3"
TRANSIENT_STATUSES = {429, 500, 502, 503, 504}
RATE_LIMIT_REASONS = {"rateLimitExceeded", "userRateLimitExceeded"}

# async (force_refresh: bool) -> access token
TokenGetter = Callable[[bool], Awaitable[str]]


def _error_reason(response: httpx.Response) -> tuple[str, str]:
    try:
        error = response.json().get("error", {})
        reason = (error.get("errors") or [{}])[0].get("reason", "")
        return reason, error.get("message", response.text)
    except ValueError:
        return "", response.text


class GoogleCalendarClient:
    def __init__(self, http: httpx.AsyncClient, token_getter: TokenGetter):
        self._http = http
        self._get_token = token_getter

    async def _request(
        self, method: str, path: str, *, params: dict | None = None, json: dict | None = None
    ) -> httpx.Response:
        attempt = 0
        force_refresh = False
        while True:
            token = await self._get_token(force_refresh)
            try:
                response = await self._http.request(
                    method,
                    f"{BASE_URL}{path}",
                    params=params,
                    json=json,
                    headers={"Authorization": f"Bearer {token}"},
                )
            except httpx.TransportError as ex:
                if attempt < settings.GOOGLE_HTTP_MAX_RETRIES:
                    attempt += 1
                    await self._backoff(attempt, f"network error: {ex}")
                    continue
                raise GoogleUnavailableError(f"Google Calendar unreachable: {ex}") from ex

            if response.status_code == 401 and not force_refresh:
                logger.info("Google returned 401, refreshing access token and retrying.")
                force_refresh = True
                continue

            reason, message = _error_reason(response) if response.status_code >= 400 else ("", "")
            transient = response.status_code in TRANSIENT_STATUSES or (
                response.status_code == 403 and reason in RATE_LIMIT_REASONS
            )
            if transient:
                if attempt < settings.GOOGLE_HTTP_MAX_RETRIES:
                    attempt += 1
                    await self._backoff(attempt, f"HTTP {response.status_code} {reason}")
                    continue
                raise GoogleUnavailableError(f"Google Calendar unavailable (HTTP {response.status_code}): {message}")
            return response

    @staticmethod
    async def _backoff(attempt: int, why: str) -> None:
        delay = settings.GOOGLE_HTTP_BACKOFF_SECONDS * (2 ** (attempt - 1)) + random.uniform(0, 0.25)
        logger.warning("Google Calendar call failed (%s). Retry %s in %.2fs", why, attempt, delay)
        await asyncio.sleep(delay)

    @staticmethod
    def _raise_for_error(response: httpx.Response) -> None:
        if response.status_code < 400:
            return
        _, message = _error_reason(response)
        if response.status_code in (404, 410):
            raise GoogleNotFoundError(message)
        if response.status_code == 409:
            raise GoogleAlreadyExistsError(message)
        raise GoogleApiError(f"Google Calendar error: {message}", google_status=response.status_code)

    @staticmethod
    def _cal(calendar_id: str) -> str:
        return quote(calendar_id, safe="")

    # ----- Events -----
    async def insert_event(self, calendar_id: str, body: dict) -> dict:
        response = await self._request("POST", f"/calendars/{self._cal(calendar_id)}/events", json=body)
        self._raise_for_error(response)
        return response.json()

    async def get_event(self, calendar_id: str, event_id: str) -> dict:
        response = await self._request("GET", f"/calendars/{self._cal(calendar_id)}/events/{quote(event_id)}")
        self._raise_for_error(response)
        return response.json()

    async def patch_event(self, calendar_id: str, event_id: str, body: dict) -> dict:
        response = await self._request(
            "PATCH", f"/calendars/{self._cal(calendar_id)}/events/{quote(event_id)}", json=body
        )
        self._raise_for_error(response)
        return response.json()

    async def delete_event(self, calendar_id: str, event_id: str) -> None:
        response = await self._request("DELETE", f"/calendars/{self._cal(calendar_id)}/events/{quote(event_id)}")
        if response.status_code in (404, 410):
            logger.info("Event %s already deleted in Google.", event_id)
            return
        self._raise_for_error(response)

    async def list_events(
        self, calendar_id: str, *, sync_token: str | None = None, page_token: str | None = None
    ) -> dict:
        """One page of events. With `sync_token` only changes since that token are returned.

        singleEvents=false -> recurring series are returned as ONE master event
        (plus separate items for modified/cancelled single occurrences).
        """
        params = {"singleEvents": "false", "showDeleted": "true", "maxResults": "250"}
        if sync_token:
            params["syncToken"] = sync_token
        if page_token:
            params["pageToken"] = page_token
        response = await self._request("GET", f"/calendars/{self._cal(calendar_id)}/events", params=params)
        if response.status_code == 410:
            raise SyncTokenExpiredError("Google sync token expired; a full sync is required.")
        self._raise_for_error(response)
        return response.json()

    # ----- Push notification channels -----
    async def watch_events(
        self, calendar_id: str, *, channel_id: str, address: str, token: str, ttl_seconds: int
    ) -> dict:
        body = {
            "id": channel_id,
            "type": "web_hook",
            "address": address,
            "token": token,
            "params": {"ttl": str(ttl_seconds)},
        }
        response = await self._request("POST", f"/calendars/{self._cal(calendar_id)}/events/watch", json=body)
        self._raise_for_error(response)
        return response.json()

    async def stop_channel(self, channel_id: str, resource_id: str) -> None:
        response = await self._request("POST", "/channels/stop", json={"id": channel_id, "resourceId": resource_id})
        if response.status_code not in (200, 204, 404):
            self._raise_for_error(response)
