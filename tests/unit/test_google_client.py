import httpx
import pytest

from app.lib.custom_exceptions import GoogleNotFoundError, GoogleUnavailableError, SyncTokenExpiredError
from app.lib.google_calendar_client import GoogleCalendarClient


def make_client(handler, tokens=None):
    tokens = tokens if tokens is not None else []

    async def token_getter(force_refresh: bool) -> str:
        tokens.append(force_refresh)
        return "fresh" if force_refresh else "stale"

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GoogleCalendarClient(http, token_getter), tokens


async def test_expired_access_token_is_refreshed_once_and_request_replayed():
    def handler(request: httpx.Request):
        if request.headers["Authorization"] == "Bearer stale":
            return httpx.Response(401, json={"error": {"message": "expired"}})
        return httpx.Response(200, json={"id": "abc"})

    client, tokens = make_client(handler)
    assert (await client.get_event("primary", "abc"))["id"] == "abc"
    assert tokens == [False, True]


async def test_transient_errors_are_retried():
    responses = iter([httpx.Response(503), httpx.Response(429), httpx.Response(200, json={"id": "ok"})])
    client, _ = make_client(lambda request: next(responses))
    assert (await client.get_event("primary", "ok"))["id"] == "ok"


async def test_persistent_outage_raises_unavailable():
    client, _ = make_client(lambda request: httpx.Response(500, json={"error": {"message": "boom"}}))
    with pytest.raises(GoogleUnavailableError):
        await client.get_event("primary", "x")


async def test_network_error_raises_unavailable():
    def handler(request):
        raise httpx.ConnectError("down")

    client, _ = make_client(handler)
    with pytest.raises(GoogleUnavailableError):
        await client.insert_event("primary", {"id": "x"})


async def test_not_found_and_expired_sync_token():
    client, _ = make_client(lambda request: httpx.Response(404, json={"error": {"message": "nope"}}))
    with pytest.raises(GoogleNotFoundError):
        await client.get_event("primary", "x")

    client, _ = make_client(lambda request: httpx.Response(410, json={"error": {"message": "gone"}}))
    with pytest.raises(SyncTokenExpiredError):
        await client.list_events("primary", sync_token="old")


async def test_delete_of_missing_event_is_not_an_error():
    client, _ = make_client(lambda request: httpx.Response(410))
    await client.delete_event("primary", "x")
