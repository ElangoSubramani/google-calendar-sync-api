"""In-memory stand-in for the Google Calendar API used by the tests.

Implements the subset of GoogleCalendarClient we use, including incremental
sync tokens, so the full two-way sync can be tested without network access.
"""

import copy
import itertools
from datetime import UTC, datetime

from app.lib.custom_exceptions import (
    GoogleAlreadyExistsError,
    GoogleApiError,
    GoogleNotFoundError,
    GoogleUnavailableError,
    SyncTokenExpiredError,
)

CALENDAR_TZ = "UTC"


class FakeGoogleCalendar:
    def __init__(self):
        self.events: dict[str, dict] = {}
        self.changed_at: dict[str, int] = {}
        self._clock = itertools.count(1)
        self._version = 0
        self.fail_next = 0  # number of upcoming calls that raise GoogleUnavailableError
        self.reject_next = False  # next write raises a permanent 400
        self.expired_tokens: set[str] = set()
        self.calls: list[str] = []
        self.channels: dict[str, dict] = {}

    # ----- helpers -----
    def _tick(self, event_id: str) -> None:
        self._version = next(self._clock)
        self.changed_at[event_id] = self._version
        item = self.events[event_id]
        item["etag"] = f'"{self._version}"'
        item["updated"] = datetime.now(UTC).isoformat().replace("+00:00", "Z")

    def _maybe_fail(self, name: str, write: bool = False) -> None:
        self.calls.append(name)
        if self.fail_next > 0:
            self.fail_next -= 1
            raise GoogleUnavailableError("Simulated Google outage")
        if write and self.reject_next:
            self.reject_next = False
            raise GoogleApiError("Simulated invalid request", google_status=400)

    # ----- "user edits directly in Google Calendar" -----
    def ui_create(self, event_id: str, **fields) -> dict:
        item = {"id": event_id, "status": "confirmed", "iCalUID": f"{event_id}@google.com", **fields}
        self.events[event_id] = item
        self._tick(event_id)
        return item

    def ui_update(self, event_id: str, **fields) -> dict:
        self.events[event_id].update(fields)
        self._tick(event_id)
        return self.events[event_id]

    def ui_delete(self, event_id: str) -> None:
        self.events[event_id]["status"] = "cancelled"
        self._tick(event_id)

    # ----- GoogleCalendarClient interface -----
    async def insert_event(self, calendar_id: str, body: dict) -> dict:
        self._maybe_fail("insert", write=True)
        if body["id"] in self.events:
            raise GoogleAlreadyExistsError()
        self.events[body["id"]] = {"status": "confirmed", "iCalUID": f"{body['id']}@google.com", **copy.deepcopy(body)}
        self._tick(body["id"])
        return copy.deepcopy(self.events[body["id"]])

    async def get_event(self, calendar_id: str, event_id: str) -> dict:
        self._maybe_fail("get")
        if event_id not in self.events:
            raise GoogleNotFoundError()
        return copy.deepcopy(self.events[event_id])

    async def patch_event(self, calendar_id: str, event_id: str, body: dict) -> dict:
        self._maybe_fail("patch", write=True)
        item = self.events.get(event_id)
        if item is None:
            raise GoogleNotFoundError()
        if item["status"] == "cancelled":
            # Real Google behaviour: PATCH on a deleted event succeeds and stays cancelled.
            item.update(copy.deepcopy(body))
            self._tick(event_id)
            return copy.deepcopy(item)
        item.update(copy.deepcopy(body))
        self._tick(event_id)
        return copy.deepcopy(item)

    async def delete_event(self, calendar_id: str, event_id: str) -> None:
        self._maybe_fail("delete")
        if event_id in self.events and self.events[event_id]["status"] != "cancelled":
            self.ui_delete(event_id)

    async def list_events(self, calendar_id: str, *, sync_token=None, page_token=None) -> dict:
        self._maybe_fail("list")
        if sync_token in self.expired_tokens:
            raise SyncTokenExpiredError("expired")
        since = int(sync_token) if sync_token else 0
        items = [
            copy.deepcopy(item)
            for eid, item in self.events.items()
            if self.changed_at[eid] > since and (sync_token or item["status"] != "cancelled")
        ]
        return {"items": items, "timeZone": CALENDAR_TZ, "nextSyncToken": str(self._version)}

    async def watch_events(self, calendar_id, *, channel_id, address, token, ttl_seconds) -> dict:
        self._maybe_fail("watch")
        self.channels[channel_id] = {"address": address, "token": token}
        return {"id": channel_id, "resourceId": f"res-{channel_id}", "expiration": "4102444800000"}

    async def stop_channel(self, channel_id: str, resource_id: str) -> None:
        self.channels.pop(channel_id, None)


def google_timed(start: str, end: str, tz: str = "Asia/Kolkata") -> dict:
    return {"start": {"dateTime": start, "timeZone": tz}, "end": {"dateTime": end, "timeZone": tz}}
