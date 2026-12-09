import enum


class EventStatus(str, enum.Enum):
    CONFIRMED = "confirmed"
    TENTATIVE = "tentative"
    CANCELLED = "cancelled"


class EventSource(str, enum.Enum):
    """Where the event was first created."""

    API = "api"
    GOOGLE = "google"


class SyncStatus(str, enum.Enum):
    """State of the outbound (DB -> Google) synchronization for a row."""

    SYNCED = "synced"
    PENDING_CREATE = "pending_create"
    PENDING_UPDATE = "pending_update"
    PENDING_DELETE = "pending_delete"
