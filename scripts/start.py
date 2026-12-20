from __future__ import annotations

import logging
import os
import sys

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("paperfind.start")


def main() -> None:
    database_url = (os.getenv("DATABASE_URL") or "").strip()
    if database_url:
        from alembic import command
        from alembic.config import Config

        logger.info("Running Alembic migrations (upgrade head)...")
        config = Config("alembic.ini")
        config.set_main_option("script_location", "alembic")
        command.upgrade(config, "head")
        logger.info("Alembic migrations complete.")
    else:
        logger.warning("DATABASE_URL is not set; starting without PostgreSQL persistence.")

    port = os.getenv("PORT", "8080")
    argv = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "0.0.0.0",
        "--port",
        str(port),
    ]
    os.execvp(sys.executable, argv)


if __name__ == "__main__":
    main()