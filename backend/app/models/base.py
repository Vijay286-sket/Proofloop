"""SQLAlchemy declarative base, mixins, naming conventions, and immutability guard."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, MetaData, event, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class ImmutabilityError(RuntimeError):
    """Raised when application code attempts to update or delete an immutable record."""


class Base(DeclarativeBase):
    """Base class for all ProofLoop ORM models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UUIDPrimaryKeyMixin:
    """Provides a UUID primary key column."""

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )


class CreatedAtMixin:
    """Provides a UTC timezone-aware creation timestamp."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class TimestampMixin(CreatedAtMixin):
    """Provides UTC creation and update timestamps for mutable entities."""

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ImmutableRecordMixin:
    """Marker mixin for append-only / immutable historical records."""


@event.listens_for(Session, "before_flush")
def _prevent_immutable_mutations(
    session: Session,
    flush_context: object,
    instances: object,
) -> None:
    """Reject ORM-level updates or deletes on immutable historical records."""
    for obj in session.dirty:
        if isinstance(obj, ImmutableRecordMixin) and session.is_modified(
            obj, include_collections=False
        ):
            raise ImmutabilityError(f"Cannot update immutable record of type {type(obj).__name__}.")

    for obj in session.deleted:
        if isinstance(obj, ImmutableRecordMixin):
            raise ImmutabilityError(f"Cannot delete immutable record of type {type(obj).__name__}.")
