import asyncio
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

from app.apis import API_ROUTERS
from app.db_layer import engine
from app.lib.exception_handler import register_exception_handlers
from app.lib.http_client import close_http_client
from app.lib.logging_config import setup_logging
from app.lib.migrations import run_migrations
from app.middlewares.logging_middleware import logging_middleware
from app.services.background_jobs import background_jobs
from config import settings

setup_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.RUN_MIGRATIONS_ON_STARTUP:
        # Alembic is synchronous -> run it in a worker thread, not on the event loop.
        await asyncio.to_thread(run_migrations)
    background_jobs.start()
    logger.info(
        "%s started (webhook url: %s)",
        settings.APP_NAME,
        settings.webhook_url or "disabled",
    )
    yield
    await background_jobs.stop()
    await close_http_client()
    await engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description=(
        "Event management with automatic two-way synchronization between Google Calendar and PostgreSQL.\n\n"
        "1. Open `/auth/google/login` in a browser to connect a Google account (OAuth 2.0).\n"
        "2. Use the `/events` endpoints. Changes made directly in Google Calendar arrive via push notifications."
    ),
    lifespan=lifespan,
)

for router, kwargs in API_ROUTERS:
    app.include_router(router, **kwargs)

register_exception_handlers(app)
app.add_middleware(BaseHTTPMiddleware, dispatch=logging_middleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials="*" not in settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["x-request-id"],
)


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=settings.API_PORT, reload=False)
