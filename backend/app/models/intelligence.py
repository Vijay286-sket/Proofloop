"""Project knowledge, AI reports and the release decisions that people make."""

import uuid
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    literal_column,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, ImmutableRecordMixin, UUIDPrimaryKeyMixin
from app.models.project import project_id_column


class KnowledgeDocument(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A policy, procedure or technical document. Its text never changes; it can be retired."""

    __tablename__ = "knowledge_documents"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('policy', 'procedure', 'regulation', 'technical')", name="valid_kind"
        ),
    )

    project_id: Mapped[uuid.UUID] = project_id_column()
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    chunks: Mapped[list["KnowledgeChunk"]] = relationship(
        back_populates="document", order_by="KnowledgeChunk.ordinal"
    )


class KnowledgeChunk(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """One searchable passage of a document."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "ordinal", name="uq_knowledge_chunks_document_ordinal"),
        Index(
            "ix_knowledge_chunks_search",
            func.to_tsvector(literal_column("'english'"), literal_column("text")),
            postgresql_using="gin",
        ),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_documents.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # None when no embedding model was configured. Keyword search still works.
    embedding: Mapped[list[float] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(128), nullable=True)

    document: Mapped[KnowledgeDocument] = relationship(back_populates="chunks")


class AiReport(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """Something a model wrote, kept with the model's name. Advice, never a verdict."""

    __tablename__ = "ai_reports"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('root_cause', 'test_drafts', 'release_narrative')", name="valid_kind"
        ),
        Index("ix_ai_reports_subject", "kind", "subject_id", "created_at"),
    )

    project_id: Mapped[uuid.UUID] = project_id_column()
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # The run, environment version or trial batch that the report is about.
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )


class ReleaseDecision(UUIDPrimaryKeyMixin, CreatedAtMixin, ImmutableRecordMixin, Base):
    """A person's approval or rejection of a release recommendation."""

    __tablename__ = "release_decisions"
    __table_args__ = (
        CheckConstraint("decision IN ('approved', 'rejected')", name="valid_decision"),
    )

    release_assessment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("release_assessments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    agent_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_versions.id", ondelete="RESTRICT"), nullable=False
    )
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )


class OtlpSpan(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A span waiting for its trace's root span, which exporters send last."""

    __tablename__ = "otlp_spans"
    __table_args__ = (
        UniqueConstraint("project_id", "trace_id", "span_id", name="uq_otlp_spans_trace_span"),
    )

    project_id: Mapped[uuid.UUID] = project_id_column()
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    span_id: Mapped[str] = mapped_column(String(32), nullable=False)
    span: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
