"""Conversion between our RecurrenceConfig and RFC 5545 RRULE lines used by Google Calendar.

Example: {"frequency": "WEEKLY", "interval": 2, "count": 5}
      -> ["RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=5"]
Google then stores ONE recurring event (a real series), not separate events.
"""
from datetime import date, datetime, time, timezone

from app.lib.datetime_utils import get_zone

SUPPORTED_FREQUENCIES = {"DAILY", "WEEKLY", "MONTHLY"}


def build_rrule(config: dict, tz_name: str) -> list[str]:
    parts = [f"FREQ={config['frequency']}"]
    if config.get("interval", 1) > 1:
        parts.append(f"INTERVAL={config['interval']}")
    if config.get("count"):
        parts.append(f"COUNT={config['count']}")
    elif config.get("end_date"):
        end_date = config["end_date"]
        if isinstance(end_date, str):
            end_date = date.fromisoformat(end_date)
        # UNTIL must be UTC for timed events. Use the last second of end_date in the event time zone.
        local_end = datetime.combine(end_date, time(23, 59, 59), tzinfo=get_zone(tz_name))
        parts.append(f"UNTIL={local_end.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}")
    return ["RRULE:" + ";".join(parts)]


def parse_rrule(lines: list[str] | None, tz_name: str) -> dict | None:
    """Best-effort reverse mapping for rules coming from Google.

    Returns None if there is no RRULE or it uses features outside our config
    (e.g. BYDAY set in the Google UI); the raw lines are still stored.
    """
    if not lines:
        return None
    rrule = next((line for line in lines if line.upper().startswith("RRULE:")), None)
    if rrule is None:
        return None

    params = {}
    for part in rrule[len("RRULE:"):].split(";"):
        if "=" in part:
            key, value = part.split("=", 1)
            params[key.upper()] = value

    frequency = params.pop("FREQ", None)
    if frequency not in SUPPORTED_FREQUENCIES:
        return None

    config: dict = {"frequency": frequency, "interval": int(params.pop("INTERVAL", 1))}
    if "COUNT" in params:
        config["count"] = int(params.pop("COUNT"))
    if "UNTIL" in params:
        config["end_date"] = _until_to_local_date(params.pop("UNTIL"), tz_name).isoformat()
    params.pop("WKST", None)
    # Google adds BYDAY / BYMONTHDAY that just repeat the start date; anything else is unsupported.
    if frequency == "WEEKLY" and "," not in params.get("BYDAY", ""):
        params.pop("BYDAY", None)
    if frequency == "MONTHLY" and "," not in params.get("BYMONTHDAY", ""):
        params.pop("BYMONTHDAY", None)
    if params:
        return None
    return config


def _until_to_local_date(value: str, tz_name: str) -> date:
    if "T" not in value:
        return datetime.strptime(value[:8], "%Y%m%d").date()
    moment = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")
    if value.endswith("Z"):
        moment = moment.replace(tzinfo=timezone.utc).astimezone(get_zone(tz_name))
    return moment.date()

