"""Decides which worker runs which trial batch, using PostgreSQL advisory locks.

PostgreSQL releases a lock when its owner's connection ends. A dead worker therefore gives up
its batch without any heartbeat or timeout.
"""

import uuid
from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, select, text
from sqlalchemy.orm import Session

from app.models.agent import AgentVersion
from app.models.trial import TrialBatch

ACTIVE_STATUSES = ("queued", "running")
_PRESENCE_KEY = 70420002


@contextmanager
def _lock_connection(engine: Engine) -> Generator[Connection, None, None]:
    # Autocommit, so that a long batch does not hold a transaction open.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        yield connection


@contextmanager
def batch_lock(db: Session, batch_id: uuid.UUID) -> Generator[bool, None, None]:
    """Try to become the only runner of a batch. Yields whether that worked."""
    key = {"key": int.from_bytes(batch_id.bytes[:8], signed=True)}
    with _lock_connection(db.get_bind().engine) as connection:
        mine = bool(connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), key))
        try:
            yield mine
        finally:
            if mine and not connection.invalidated:
                connection.execute(text("SELECT pg_advisory_unlock(:key)"), key)


def next_batch_id(db: Session) -> uuid.UUID | None:
    """Return the oldest unfinished batch that nobody is running."""
    candidates = db.scalars(
        select(TrialBatch.id)
        .join(AgentVersion, AgentVersion.id == TrialBatch.agent_version_id)
        # An agent that connects itself runs its own trials.
        .where(TrialBatch.status.in_(ACTIVE_STATUSES), AgentVersion.adapter_type != "sdk")
        .order_by(TrialBatch.created_at, TrialBatch.id)
    ).all()
    for batch_id in candidates:
        with batch_lock(db, batch_id) as free:
            if free:
                return batch_id
    return None


@contextmanager
def worker_presence(engine: Engine) -> Generator[Connection, None, None]:
    """Show that a worker is on for as long as this block runs."""
    key = {"key": _PRESENCE_KEY}
    with _lock_connection(engine) as connection:
        connection.execute(text("SELECT pg_advisory_lock_shared(:key)"), key)
        try:
            yield connection
        finally:
            if not connection.invalidated:
                connection.execute(text("SELECT pg_advisory_unlock_shared(:key)"), key)


def is_worker_online(db: Session) -> bool:
    """Tell whether any worker is on, without taking a lock."""
    return bool(
        db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted "
                "AND classid = 0 AND objid = :key AND objsubid = 1 AND database = "
                "(SELECT oid FROM pg_database WHERE datname = current_database()))"
            ),
            {"key": _PRESENCE_KEY},
        )
    )
