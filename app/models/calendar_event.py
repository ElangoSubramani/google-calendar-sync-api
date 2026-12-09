import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base_model import BaseModel
from app.models.enum_model import EventSource, EventStatus, SyncStatus


def _enum(enum_cls, name):
    # Stored as VARCHAR + CHECK constraint (no native PG enum) -> simpler migrations.
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        length=32,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class CalendarEvent(BaseModel):
    """Local copy of a Google Calendar event.

    `id` is the local event id; `google_event_id` is the Google id. For events
    created through the API we generate the Google id ourselves (the local UUID
    in hex), which makes inserts idempotent and removes create/webhook races.
    """

    __tablename__ = "calendar_events"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "calendar_id", "google_event_id", name="uq_calendar_events_account_calendar_google_event"
        ),
        Index("ix_calendar_events_account_start", "account_id", "start_at"),
        Index("ix_calendar_events_sync_retry", "sync_status", "next_retry_at"),
        CheckConstraint("end_at >= start_at", name="end_after_start"),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("google_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    calendar_id: Mapped[str] = mapped_column(String(255), nullable=False)

    # --- Mapping to Google ---
    google_event_id: Mapped[str] = mapped_column(String(1024), nullable=False)
    google_ical_uid: Mapped[str | None] = mapped_column(String(1024))
    google_etag: Mapped[str | None] = mapped_column(String(255))
    google_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # --- Event fields ---
    title: Mapped[str] = mapped_column(String(1024), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(String(1024))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    is_all_day: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    status: Mapped[EventStatus] = mapped_column(
        _enum(EventStatus, "event_status"), nullable=False, default=EventStatus.CONFIRMED
    )
    source: Mapped[EventSource] = mapped_column(_enum(EventSource, "event_source"), nullable=False)

    # --- Recurrence ---
    # Structured config (frequency/interval/until/count) and the raw RFC 5545 lines sent to Google.
    recurrence: Mapped[dict | None] = mapped_column(JSONB)
    recurrence_rules: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    # Set only for a modified/cancelled single occurrence of a series (created in Google).
    recurring_event_id: Mapped[str | None] = mapped_column(String(1024), index=True)
    parent_event_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("calendar_events.id", ondelete="SET NULL"), index=True
    )
    original_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # --- Soft delete ---
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # --- Outbound sync bookkeeping (retry) ---
    sync_status: Mapped[SyncStatus] = mapped_column(
        _enum(SyncStatus, "sync_status"), nullable=False, default=SyncStatus.SYNCED
    )
    sync_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_error: Mapped[str | None] = mapped_column(Text)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    account = relationship("GoogleAccount", back_populates="events")
