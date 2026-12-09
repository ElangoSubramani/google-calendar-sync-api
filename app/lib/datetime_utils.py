from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def get_zone(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError) as ex:
        raise ValueError(f"Unknown time zone: {tz_name}") from ex


def localize(value: datetime, tz_name: str) -> datetime:
    """Attach `tz_name` to a naive datetime; aware datetimes are returned unchanged."""
    if value.tzinfo is None:
        return value.replace(tzinfo=get_zone(tz_name))
    return value


def start_of_day(value: date, tz_name: str) -> datetime:
    return datetime.combine(value, time.min, tzinfo=get_zone(tz_name))


def parse_rfc3339(value: str) -> datetime:
    # Google returns e.g. "2026-01-05T10:00:00+05:30" or "2026-01-05T04:30:00.000Z"
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
