"""Creates a GoogleCalendarClient bound to one account's OAuth tokens.

Kept as a swappable module-level factory so tests can plug in a fake Google Calendar.
"""

import uuid
from collections.abc import Callable
from functools import partial

from app.lib.google_calendar_client import GoogleCalendarClient
from app.lib.http_client import get_http_client

CalendarClientFactory = Callable[[uuid.UUID], GoogleCalendarClient]


def default_client_factory(account_id: uuid.UUID) -> GoogleCalendarClient:
    from app.services.google_auth_service import GoogleAuthService

    return GoogleCalendarClient(get_http_client(), partial(GoogleAuthService.get_access_token, account_id))


_factory: CalendarClientFactory = default_client_factory


def get_client_factory() -> CalendarClientFactory:
    return _factory


def set_client_factory(factory: CalendarClientFactory | None) -> None:
    global _factory
    _factory = factory or default_client_factory
