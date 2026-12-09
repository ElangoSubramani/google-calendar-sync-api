import uuid
from datetime import datetime
from typing import Optional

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
    email: Optional[str] = None
    calendar_id: Optional[str] = None
    access_token_expires_at: Optional[datetime] = None
    webhook_active: bool = False
    webhook_expires_at: Optional[datetime] = None
    last_full_sync_at: Optional[datetime] = None
    last_incremental_sync_at: Optional[datetime] = None
    message: str
