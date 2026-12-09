import uuid
from datetime import datetime

from pydantic import BaseModel


class GoogleAccountResponse(BaseModel):
    account_id: uuid.UUID
    email: str
    calendar_id: str
    webhook_enabled: bool
    message: str


class GoogleLoginUrlResponse(BaseModel):
    authorization_url: str
    message: str


class GoogleConnectionStatus(BaseModel):
    connected: bool
    email: str | None = None
    calendar_id: str | None = None
    access_token_expires_at: datetime | None = None
    webhook_active: bool = False
    webhook_expires_at: datetime | None = None
    last_full_sync_at: datetime | None = None
    last_incremental_sync_at: datetime | None = None
    message: str
