"""Application configuration.

Every value comes from environment variables (or a local `.env` file).
Secrets such as the Google client secret and the token encryption key are
never hard-coded.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Application ---
    APP_NAME: str = "Google Calendar Sync API"
    APP_ENV: str = "local"
    LOG_LEVEL: str = "INFO"
    API_PORT: int = 8000
    # Comma-separated list of allowed origins, or "*" for all.
    CORS_ALLOW_ORIGINS: str = "*"

    # --- PostgreSQL ---
    DB_DRIVER: str = "postgresql+asyncpg"
    DB_HOST: str = "localhost"
    DB_PORT: int = 5435
    DB_NAME: str = "calendar_sync"
    DB_USER: str = "postgres"
    DB_PASSWORD: str = "postgres"
    DB_POOL_SIZE: int = 10
    DB_USE_NULL_POOL: bool = False  # used by the test-suite
    RUN_MIGRATIONS_ON_STARTUP: bool = True

    # --- Google OAuth 2.0 ---
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI: str = "http://localhost:8000/auth/google/callback"
    GOOGLE_SCOPES: str = "openid email https://www.googleapis.com/auth/calendar.events"
    GOOGLE_CALENDAR_ID: str = "primary"

    # Secret used to sign the OAuth `state` parameter (CSRF protection).
    OAUTH_STATE_SECRET: str = ""
    # Fernet key used to encrypt Google access/refresh tokens at rest.
    TOKEN_ENCRYPTION_KEY: str = ""

    # --- Google Calendar HTTP client ---
    GOOGLE_HTTP_TIMEOUT_SECONDS: float = 15.0
    GOOGLE_HTTP_MAX_RETRIES: int = 3
    GOOGLE_HTTP_BACKOFF_SECONDS: float = 1.0

    # --- Google -> DB sync (push notifications / webhooks) ---
    # Public HTTPS base URL that Google can reach, e.g. an ngrok URL.
    PUBLIC_BASE_URL: str = ""
    WEBHOOK_CHANNEL_TTL_SECONDS: int = 7 * 24 * 3600
    WEBHOOK_RENEW_BEFORE_SECONDS: int = 6 * 3600
    CHANNEL_RENEW_CHECK_INTERVAL_SECONDS: int = 900

    # --- DB -> Google retry worker (failed outbound sync) ---
    RETRY_WORKER_ENABLED: bool = True
    RETRY_WORKER_INTERVAL_SECONDS: int = 30
    RETRY_MAX_ATTEMPTS: int = 8
    RETRY_BASE_DELAY_SECONDS: int = 30

    @property
    def database_url(self) -> str:
        return URL.create(
            drivername=self.DB_DRIVER,
            username=self.DB_USER,
            password=self.DB_PASSWORD,
            host=self.DB_HOST,
            port=self.DB_PORT,
            database=self.DB_NAME,
        ).render_as_string(hide_password=False)

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ALLOW_ORIGINS.split(",") if origin.strip()]

    @property
    def webhook_url(self) -> str | None:
        if not self.PUBLIC_BASE_URL:
            return None
        return f"{self.PUBLIC_BASE_URL.rstrip('/')}/webhooks/google-calendar"

    @property
    def google_scopes(self) -> list[str]:
        return self.GOOGLE_SCOPES.split()


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
