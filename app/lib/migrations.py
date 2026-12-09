"""Apply Alembic migrations programmatically (used at application startup)."""

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parents[2]
logger = logging.getLogger(__name__)


def alembic_config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["configure_logger"] = False  # keep the application's logging setup
    return cfg


def run_migrations() -> None:
    logger.info("Applying database migrations (alembic upgrade head)...")
    command.upgrade(alembic_config(), "head")
    logger.info("Database schema is up to date.")
