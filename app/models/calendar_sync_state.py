import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base_model import BaseModel


class CalendarSyncState(BaseModel):
    """Per account+calendar: the Google incremental sync token and the active push channel."""

    __tablename__ = "calendar_sync_states"
    __table_args__ = (UniqueConstraint("account_id", "calendar_id", name="uq_calendar_sync_states_account_calendar"),)

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("google_accounts.id", ondelete="CASCADE"), nullable=False
    )
    calendar_id: Mapped[str] = mapped_column(String(255), nullable=False)

    sync_token: Mapped[str | None] = mapped_column(Text)
    last_full_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_incremental_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    channel_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    channel_resource_id: Mapped[str | None] = mapped_column(String(255))
    channel_token: Mapped[str | None] = mapped_column(String(255))
    channel_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_message_number: Mapped[int | None] = mapped_column(BigInteger)

    account = relationship("GoogleAccount", back_populates="sync_states")
