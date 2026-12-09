"""Domain exceptions. They are mapped to HTTP responses in `exception_handler.py`."""


class AppException(Exception):
    status_code = 500
    error_code = "INTERNAL_ERROR"

    def __init__(self, message: str = "An unexpected error occurred."):
        super().__init__(message)
        self.message = message


class RecordNotFoundError(AppException):
    status_code = 404
    error_code = "NOT_FOUND"


class InvalidDataException(AppException):
    status_code = 422
    error_code = "INVALID_DATA"


class ConflictError(AppException):
    status_code = 409
    error_code = "CONFLICT"


class OAuthStateError(AppException):
    status_code = 400
    error_code = "INVALID_OAUTH_STATE"


class GoogleAuthRequiredError(AppException):
    """No connected Google account, or the refresh token was revoked/expired."""

    status_code = 401
    error_code = "GOOGLE_AUTH_REQUIRED"


class GoogleApiError(AppException):
    """Google rejected the request with a non-retryable error (4xx)."""

    status_code = 502
    error_code = "GOOGLE_API_ERROR"

    def __init__(self, message: str, google_status: int | None = None):
        super().__init__(message)
        self.google_status = google_status
        # A 400 from Google almost always means the event payload was invalid.
        if google_status == 400:
            self.status_code = 422


class GoogleUnavailableError(AppException):
    """Transient Google failure (network, 5xx, rate limit) after in-call retries."""

    status_code = 503
    error_code = "GOOGLE_UNAVAILABLE"


class GoogleNotFoundError(GoogleApiError):
    """Event does not exist in Google Calendar (404 / 410 on a single resource)."""

    def __init__(self, message: str = "Resource not found in Google Calendar."):
        super().__init__(message, google_status=404)


class GoogleAlreadyExistsError(GoogleApiError):
    """409 on insert: an event with the same client-supplied id already exists."""

    def __init__(self, message: str = "Event already exists in Google Calendar."):
        super().__init__(message, google_status=409)


class SyncTokenExpiredError(AppException):
    """Google returned 410 for a list call: the stored syncToken is no longer valid."""


class ForbiddenError(AppException):
    status_code = 403
    error_code = "FORBIDDEN"


class ConfigurationError(AppException):
    status_code = 500
    error_code = "NOT_CONFIGURED"
