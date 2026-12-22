"""Run queued trials. Keep one of these running next to the API.

uv run python -m app.cli.worker

Each batch runs in a process of its own. That process always loads the agent's current code,
and an agent that crashes or hangs cannot take the worker down with it.
"""

import argparse
import logging
import os
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from types import FrameType

from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import enable_agent_code_paths, get_settings
from app.core.exceptions import AppError
from app.core.logging import configure_logging
from app.database.session import create_db_engine, create_session_factory
from app.services import trial_service
from app.services.trial_queue import next_batch_id, worker_presence

logger = logging.getLogger("proofloop.worker")

POLL_SECONDS = 2.0
DATABASE_RETRY_SECONDS = 5.0


def run_one(batch_id: uuid.UUID) -> int:
    """Run one batch in this process. Anything but 0 means that it did not end properly."""
    settings = get_settings()
    enable_agent_code_paths(settings)
    engine = create_db_engine(settings)
    if engine is None:
        return 1
    try:
        with create_session_factory(engine)() as db:
            batch = trial_service.run_batch(db, batch_id=batch_id, settings=settings)
            logger.info("Trial batch ended", extra={"batch_id": batch.id, "status": batch.status})
    except AppError as exc:
        logger.error("Trial batch failed", extra={"batch_id": batch_id, "code": exc.code})
        return 1
    except Exception:
        logger.exception("Trial batch crashed", extra={"batch_id": batch_id})
        return 1
    return 0


def start_process(batch_id: uuid.UUID) -> int:
    """Run one batch in a new process and wait for it."""
    process = subprocess.Popen([sys.executable, "-m", "app.cli.worker", "--batch", str(batch_id)])
    try:
        return process.wait()
    finally:
        # Only still running if this worker is being stopped. The batch stays unfinished, so
        # the next worker resumes it.
        if process.poll() is None:
            process.terminate()
            process.wait()


def work_once(
    sessions: Callable[[], AbstractContextManager[Session]],
    start: Callable[[uuid.UUID], int] = start_process,
) -> bool:
    """Run the oldest waiting batch. Returns False if there was nothing to do."""
    with sessions() as db:
        batch_id = next_batch_id(db)
    if batch_id is None:
        return False
    logger.info("Starting trial batch", extra={"batch_id": batch_id})
    if start(batch_id) != 0:
        with sessions() as db:
            trial_service.close_crashed_batch(db, batch_id=batch_id)
    return True


def serve(engine: Engine) -> None:
    """Look for work until stopped, waiting out any database outage."""
    sessions = create_session_factory(engine)
    while True:
        try:
            with worker_presence(engine) as presence:
                logger.info("Worker is ready")
                while True:
                    # Fails if the connection was lost, and then a new one is made.
                    presence.execute(text("SELECT 1"))
                    if not work_once(sessions):
                        time.sleep(POLL_SECONDS)
        except OperationalError:
            logger.warning("Database is unavailable. Trying again soon.")
            time.sleep(DATABASE_RETRY_SECONDS)


def _stop(_signal: int, _frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    """Serve until stopped, or run the single batch named by --batch."""
    parser = argparse.ArgumentParser(description="Run queued trials.")
    parser.add_argument("--batch", type=uuid.UUID, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level)
    signal.signal(signal.SIGTERM, _stop)
    try:
        if args.batch:
            return run_one(args.batch)
        engine = create_db_engine(settings)
        if engine is None:
            print("DATABASE_URL is not configured.", file=sys.stderr)
            return 1
        serve(engine)
    except KeyboardInterrupt:
        logger.info("Stopped")
        return 130
    return 0


if __name__ == "__main__":
    exit_code = main()
    # A timed-out agent may still be running in a thread, and would block a normal exit.
    logging.shutdown()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(exit_code)
