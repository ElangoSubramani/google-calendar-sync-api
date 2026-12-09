"""Translation between CalendarEvent rows and Google Calendar event resources."""

from datetime import date, datetime, timedelta

from app.lib.datetime_utils import parse_rfc3339, start_of_day
from app.lib.recurrence import parse_rrule
from app.models import CalendarEvent, EventStatus

DEFAULT_TITLE = "(No title)"


def to_google_body(event: CalendarEvent, *, include_id: bool = False) -> dict:
    """Body for events.insert / events.patch."""
    if event.is_all_day:
        start = {"date": event.start_at.date().isoformat()}
        end = {"date": event.end_at.date().isoformat()}
    else:
        start = {"dateTime": event.start_at.isoformat(), "timeZone": event.timezone}
        end = {"dateTime": event.end_at.isoformat(), "timeZone": event.timezone}

    body = {
        "summary": event.title,
        "description": event.description,
        "location": event.location,
        "start": start,
        "end": end,
        # Lets us recognise our own events if they ever come back without a local row.
        "extendedProperties": {"private": {"local_event_id": str(event.id)}},
    }
    if include_id:
        body["id"] = event.google_event_id
    if event.recurring_event_id is None:
        # Only a series master may carry recurrence; [] clears it on PATCH.
        body["recurrence"] = event.recurrence_rules or []
    return body


def _parse_when(value: dict, fallback_tz: str) -> tuple[datetime, str, bool]:
    tz_name = value.get("timeZone") or fallback_tz
    if "dateTime" in value:
        return parse_rfc3339(value["dateTime"]), tz_name, False
    return start_of_day(date.fromisoformat(value["date"]), tz_name), tz_name, True


def from_google(item: dict, *, account_id, calendar_id: str, calendar_tz: str, parent_event_id=None) -> dict:
    """Column values for an upsert from a Google event resource."""
    values = {
        "account_id": account_id,
        "calendar_id": calendar_id,
        "google_event_id": item["id"],
        "google_ical_uid": item.get("iCalUID"),
        "google_etag": item.get("etag"),
        "google_updated_at": parse_rfc3339(item["updated"]) if item.get("updated") else None,
        "recurring_event_id": item.get("recurringEventId"),
        "parent_event_id": parent_event_id,
        "original_start_at": None,
        "is_deleted": False,
        "deleted_at": None,
        "sync_attempts": 0,
        "next_retry_at": None,
        "last_sync_error": None,
    }
    if item.get("originalStartTime"):
        values["original_start_at"], _, _ = _parse_when(item["originalStartTime"], calendar_tz)

    start_at, tz_name, all_day = _parse_when(item["start"], calendar_tz)
    end_at, _, _ = _parse_when(item["end"], tz_name)
    if end_at < start_at:
        end_at = start_at + (timedelta(days=1) if all_day else timedelta(0))

    rules = item.get("recurrence") or None
    values.update(
        title=item.get("summary") or DEFAULT_TITLE,
        description=item.get("description"),
        location=item.get("location"),
        start_at=start_at,
        end_at=end_at,
        timezone=tz_name,
        is_all_day=all_day,
        status=EventStatus(item.get("status", "confirmed")),
        recurrence_rules=rules,
        recurrence=parse_rrule(rules, tz_name),
    )
    return values


def cancelled_occurrence_values(item: dict, parent: CalendarEvent, *, account_id, calendar_id: str) -> dict:
    """A single deleted occurrence of a series (Google sends only id + originalStartTime)."""
    original_start, _, _ = _parse_when(item["originalStartTime"], parent.timezone)
    duration = parent.end_at - parent.start_at
    return {
        "account_id": account_id,
        "calendar_id": calendar_id,
        "google_event_id": item["id"],
        "google_etag": item.get("etag"),
        "recurring_event_id": item.get("recurringEventId"),
        "parent_event_id": parent.id,
        "original_start_at": original_start,
        "title": parent.title,
        "start_at": original_start,
        "end_at": original_start + duration,
        "timezone": parent.timezone,
        "is_all_day": parent.is_all_day,
        "status": EventStatus.CANCELLED,
        "is_deleted": True,
    }
