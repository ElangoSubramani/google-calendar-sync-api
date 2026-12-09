from datetime import date

import pytest

from app.lib.recurrence import build_rrule, parse_rrule
from app.schema_models import EventCreateRequest, RecurrenceConfig


def test_daily_rule():
    assert build_rrule({"frequency": "DAILY", "interval": 1}, "UTC") == ["RRULE:FREQ=DAILY"]


def test_weekly_custom_interval_with_count():
    assert build_rrule({"frequency": "WEEKLY", "interval": 2, "count": 5}, "UTC") == [
        "RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=5"
    ]


def test_monthly_until_is_converted_to_utc_end_of_local_day():
    # 2027-01-31 23:59:59 in Asia/Kolkata (UTC+5:30) == 2027-01-31 18:29:59 UTC
    rule = build_rrule({"frequency": "MONTHLY", "interval": 1, "end_date": "2027-01-31"}, "Asia/Kolkata")
    assert rule == ["RRULE:FREQ=MONTHLY;UNTIL=20270131T182959Z"]


@pytest.mark.parametrize(
    "config",
    [
        {"frequency": "DAILY", "interval": 3},
        {"frequency": "WEEKLY", "interval": 1, "count": 10},
        {"frequency": "MONTHLY", "interval": 2, "end_date": "2027-06-30"},
    ],
)
def test_round_trip(config):
    assert parse_rrule(build_rrule(config, "Asia/Kolkata"), "Asia/Kolkata") == config


def test_parse_google_weekly_with_single_byday():
    assert parse_rrule(["RRULE:FREQ=WEEKLY;BYDAY=MO"], "UTC") == {"frequency": "WEEKLY", "interval": 1}


def test_parse_unsupported_rule_returns_none():
    assert parse_rrule(["RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR"], "UTC") is None
    assert parse_rrule(["RRULE:FREQ=YEARLY"], "UTC") is None
    assert parse_rrule(None, "UTC") is None


def test_end_date_and_count_are_mutually_exclusive():
    with pytest.raises(ValueError):
        RecurrenceConfig(frequency="DAILY", end_date=date(2027, 1, 1), count=3)


def test_create_request_validation():
    with pytest.raises(ValueError):
        EventCreateRequest(title="x", start_time="2026-12-15T10:00", end_time="2026-12-15T09:00", timezone="UTC")
    with pytest.raises(ValueError):
        EventCreateRequest(title="x", start_time="2026-12-15T10:00", end_time="2026-12-15T11:00", timezone="Mars/Base")
    req = EventCreateRequest(
        title="x", start_time="2026-12-15T10:00", end_time="2026-12-15T11:00", timezone="Asia/Kolkata"
    )
    assert req.start_time.utcoffset().total_seconds() == 5.5 * 3600  # naive time interpreted in the event zone
