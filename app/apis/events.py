import uuid

from fastapi import APIRouter, Body, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db_layer import get_db_session
from app.schema_models import EventCreateRequest, EventListQuery, EventListResponse, EventResponse, EventUpdateRequest
from app.services.client_factory import get_client_factory
from app.services.event_service import EventService

events_router = APIRouter(tags=["Events"])

ERRORS = {
    401: {"description": "No Google account connected / access revoked"},
    404: {"description": "Event not found"},
    422: {"description": "Validation error"},
    502: {"description": "Google Calendar rejected the request"},
}


_BASE = {
    "title": "Sprint planning",
    "description": "Plan the next sprint",
    "start_time": "2026-12-15T10:00:00",
    "end_time": "2026-12-15T11:00:00",
    "timezone": "Asia/Kolkata",
    "location": "Meeting room 1",
}
CREATE_EXAMPLES = {
    "single": {"summary": "Single (non-recurring) event", "value": _BASE},
    "daily_count": {
        "summary": "Daily, 10 occurrences",
        "value": {**_BASE, "title": "Daily standup", "recurrence": {"frequency": "DAILY", "interval": 1, "count": 10}},
    },
    "weekly_interval_end_date": {
        "summary": "Every 2 weeks until an end date (custom interval)",
        "value": {
            **_BASE,
            "title": "Bi-weekly review",
            "recurrence": {"frequency": "WEEKLY", "interval": 2, "end_date": "2027-03-31"},
        },
    },
    "monthly_count": {
        "summary": "Monthly, 6 occurrences",
        "value": {
            **_BASE,
            "title": "Monthly report",
            "recurrence": {"frequency": "MONTHLY", "interval": 1, "count": 6},
        },
    },
    "every_3_days_forever": {
        "summary": "Every 3 days, no end",
        "value": {**_BASE, "title": "Water the plants", "recurrence": {"frequency": "DAILY", "interval": 3}},
    },
}
UPDATE_EXAMPLES = {
    "rename_move": {
        "summary": "Change title and time",
        "value": {
            "title": "Sprint planning (moved)",
            "start_time": "2026-12-15T14:00:00",
            "end_time": "2026-12-15T15:00:00",
        },
    },
    "change_series_rule": {
        "summary": "Change the whole series to weekly, 8 occurrences",
        "value": {"recurrence": {"frequency": "WEEKLY", "interval": 1, "count": 8}},
    },
    "remove_recurrence": {"summary": "Turn a series into a single event", "value": {"recurrence": None}},
    "clear_location": {"summary": "Clear an optional field", "value": {"location": None}},
}


def get_event_service(session: AsyncSession = Depends(get_db_session)) -> EventService:
    return EventService(session, get_client_factory())


@events_router.post("", response_model=EventResponse, status_code=status.HTTP_201_CREATED, responses=ERRORS)
async def create_event(
    request: EventCreateRequest = Body(..., openapi_examples=CREATE_EXAMPLES),
    service: EventService = Depends(get_event_service),
):
    """Create a normal or recurring event in PostgreSQL and Google Calendar.

    If Google is temporarily unavailable the event is still stored with
    `sync_status=pending_create` and pushed automatically by the retry worker.
    """
    return EventResponse.from_model(await service.create_event(request))


@events_router.get("", response_model=EventListResponse, responses=ERRORS)
async def list_events(query: EventListQuery = Depends(), service: EventService = Depends(get_event_service)):
    """Retrieve all events (paginated, with optional filters)."""
    items, total = await service.list_events(query)
    return EventListResponse(
        items=[EventResponse.from_model(e) for e in items], total=total, page=query.page, per_page=query.per_page
    )


@events_router.get("/{event_id}", response_model=EventResponse, responses=ERRORS)
async def get_event(event_id: uuid.UUID, service: EventService = Depends(get_event_service)):
    """Retrieve a specific event by its local id."""
    return EventResponse.from_model(await service.get_event(event_id))


@events_router.patch(
    "/{event_id}", response_model=EventResponse, responses={**ERRORS, 409: {"description": "Deleted in Google"}}
)
async def update_event(
    event_id: uuid.UUID,
    request: EventUpdateRequest = Body(..., openapi_examples=UPDATE_EXAMPLES),
    service: EventService = Depends(get_event_service),
):
    """Update an event. For a recurring event this updates the whole series."""
    return EventResponse.from_model(await service.update_event(event_id, request))


@events_router.delete("/{event_id}", status_code=status.HTTP_204_NO_CONTENT, responses=ERRORS)
async def delete_event(event_id: uuid.UUID, service: EventService = Depends(get_event_service)):
    """Delete an event. For a recurring event this deletes the whole series."""
    await service.delete_event(event_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
