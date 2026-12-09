from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base_model import BaseModel


class GoogleAccount(BaseModel):
    """A Google user connected through OAuth 2.0. Tokens are stored encrypted."""

    __tablename__ = "google_accounts"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    google_subject: Mapped[str | None] = mapped_column(String(255), unique=True)
    access_token_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    refresh_token_encrypted: Mapped[str | None] = mapped_column(Text)
    token_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    scopes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    calendar_id: Mapped[str] = mapped_column(String(255), nullable=False, default="primary")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")

    events = relationship("CalendarEvent", back_populates="account", passive_deletes=True)
    sync_states = relationship("CalendarSyncState", back_populates="account", passive_deletes=True)
