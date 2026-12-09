"""Request / response models for the /events API (kept separate from ORM models)."""

import enum
import uuid
from datetime import date, datetime

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.lib.datetime_utils import get_zone, localize


class Frequency(str, enum.Enum):
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"
    MONTHLY = "MONTHLY"


class RecurrenceConfig(BaseModel):
    """Recurrence configuration.

    - frequency: DAILY / WEEKLY / MONTHLY
    - interval:  custom repetition interval (every N days/weeks/months)
    - end_date:  recurrence end date (inclusive)            } at most one
    - count:     fixed number of occurrences                }
    """

    model_config = ConfigDict(extra="forbid")

    frequency: Frequency = Field(
        ..., description="How often it repeats: `DAILY`, `WEEKLY` or `MONTHLY`.", examples=["WEEKLY"]
    )
    interval: int = Field(
        1,
        ge=1,
        le=999,
        description="Custom repetition interval: every N days/weeks/months (1 = every time).",
        examples=[2],
    )
    end_date: date | None = Field(
        None,
        description="Recurrence end date (inclusive, in the event time zone). Cannot be combined with `count`.",
        examples=["2027-03-31"],
    )
    count: int | None = Field(
        None,
        ge=1,
        le=1000,
        description="Fixed number of occurrences. Cannot be combined with `end_date`.",
        examples=[10],
    )

    @model_validator(mode="after")
    def _end_date_xor_count(self):
        if self.end_date is not None and self.count is not None:
            raise ValueError("Provide either `end_date` or `count`, not both.")
        return self


def _validate_timezone(value: str) -> str:
    get_zone(value)  # raises ValueError for unknown zones
    return value


class EventCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=1024, examples=["Sprint planning"])
    description: str | None = Field(None, max_length=8192, examples=["Plan the next sprint"])
    start_time: datetime = Field(
        ...,
        description="Start date & time. A naive value is interpreted in `timezone`.",
        examples=["2026-12-15T10:00:00"],
    )
    end_time: datetime = Field(..., description="End date & time.", examples=["2026-12-15T11:00:00"])
    timezone: str = Field(..., description="IANA time zone.", examples=["Asia/Kolkata"])
    location: str | None = Field(None, max_length=1024, examples=["Meeting room 1"])
    recurrence: RecurrenceConfig | None = None

    _tz = field_validator("timezone")(_validate_timezone)

    @model_validator(mode="after")
    def _validate_times(self):
        self.start_time = localize(self.start_time, self.timezone)
        self.end_time = localize(self.end_time, self.timezone)
        if self.end_time <= self.start_time:
            raise ValueError("`end_time` must be after `start_time`.")
        if self.recurrence and self.recurrence.end_date:
            local_start = self.start_time.astimezone(get_zone(self.timezone)).date()
            if self.recurrence.end_date < local_start:
                raise ValueError("`recurrence.end_date` must not be before the event start date.")
        return self


class EventUpdateRequest(BaseModel):
    """PATCH body: only the provided fields change. `recurrence: null` removes recurrence."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(None, min_length=1, max_length=1024)
    description: str | None = Field(None, max_length=8192)
    start_time: datetime | None = None
    end_time: datetime | None = None
    timezone: str | None = None
    location: str | None = Field(None, max_length=1024)
    recurrence: RecurrenceConfig | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value):
        return _validate_timezone(value) if value is not None else value

    @model_validator(mode="after")
    def _not_empty(self):
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided.")
        for name in ("title", "start_time", "end_time", "timezone"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"`{name}` cannot be null.")
        return self


class EventResponse(BaseModel):
    id: uuid.UUID
    google_event_id: str
    title: str
    description: str | None
    start_time: datetime
    end_time: datetime
    timezone: str
    location: str | None
    is_all_day: bool
    recurrence: RecurrenceConfig | None
    recurrence_rules: list[str] | None = Field(None, description="Raw RFC 5545 lines as stored in Google.")
    recurring_event_id: str | None = Field(None, description="Set for a single modified occurrence of a series.")
    status: str
    source: str
    sync_status: str
    last_sync_error: str | None
    is_deleted: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, event) -> "EventResponse":
        zone = get_zone(event.timezone)
        recurrence = None
        if event.recurrence:
            try:
                recurrence = RecurrenceConfig.model_validate(event.recurrence)
            except ValueError:
                recurrence = None  # rule from Google that our simple config cannot express
        return cls(
            id=event.id,
            google_event_id=event.google_event_id,
            title=event.title,
            description=event.description,
            start_time=event.start_at.astimezone(zone),
            end_time=event.end_at.astimezone(zone),
            timezone=event.timezone,
            location=event.location,
            is_all_day=event.is_all_day,
            recurrence=recurrence,
            recurrence_rules=event.recurrence_rules,
            recurring_event_id=event.recurring_event_id,
            status=event.status.value,
            source=event.source.value,
            sync_status=event.sync_status.value,
            last_sync_error=event.last_sync_error,
            is_deleted=event.is_deleted,
            created_at=event.created_at,
            updated_at=event.updated_at,
        )


class EventListResponse(BaseModel):
    items: list[EventResponse]
    total: int
    page: int
    per_page: int


class EventListQuery(BaseModel):
    """Filtering + pagination for GET /events."""

    page: int = Query(1, ge=1)
    per_page: int = Query(20, ge=1, le=100)
    start_from: datetime | None = Query(None, description="Events ending at/after this instant.")
    start_to: datetime | None = Query(None, description="Events starting at/before this instant.")
    search: str | None = Query(None, min_length=1, max_length=256, description="Search in title/description.")
    recurring: bool | None = Query(None, description="true = only recurring series, false = only single events.")
    include_deleted: bool = Query(False, description="Include soft-deleted events.")
