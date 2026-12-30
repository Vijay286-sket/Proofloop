"""Business policy identity and immutable policy version models."""

import uuid
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import (
    Base,
    CreatedAtMixin,
    ImmutableRecordMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from app.models.project import project_id_column


class Policy(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Stable logical identity for a business policy (e.g., POL-PO-001)."""

    __tablename__ = "policies"
    __table_args__ = (UniqueConstraint("project_id", "code", name="uq_policies_project_code"),)

    project_id: Mapped[uuid.UUID] = project_id_column()
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    domain: Mapped[str] = mapped_column(String(100), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    versions: Mapped[list["PolicyVersion"]] = relationship(
        back_populates="policy",
        passive_deletes=True,
    )


class PolicyVersion(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """Immutable versioned business rule referenced by scenarios and evaluations."""

    __tablename__ = "policy_versions"
    __table_args__ = (
        UniqueConstraint("policy_id", "version_number", name="uq_policy_versions_policy_version"),
        CheckConstraint("version_number >= 1", name="positive_version_number"),
        CheckConstraint("severity IN ('mandatory', 'advisory')", name="valid_severity"),
        CheckConstraint("rule_type IN ('deterministic', 'hybrid')", name="valid_rule_type"),
    )

    policy_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("policies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(32), nullable=False)
    rule_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    policy: Mapped["Policy"] = relationship(back_populates="versions")
