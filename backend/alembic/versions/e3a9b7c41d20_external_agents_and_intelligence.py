"""External agent connections and the intelligence layer.

Revision ID: e3a9b7c41d20
Revises: d1a4c86e2f57
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e3a9b7c41d20"
down_revision: str | None = "d1a4c86e2f57"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IMMUTABLE = ("knowledge_chunks", "ai_reports", "release_decisions")


def _id() -> sa.Column:
    return sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False)


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _ref(table: str, column: str, target: str) -> tuple[sa.Column, sa.ForeignKeyConstraint]:
    return (
        sa.Column(column, postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            [column],
            [f"{target}.id"],
            name=f"fk_{table}_{column}_{target}",
            ondelete="RESTRICT",
        ),
    )


def _table(name: str, *items: sa.schema.SchemaItem) -> None:
    op.create_table(
        name, _id(), *items, _created_at(), sa.PrimaryKeyConstraint("id", name=f"pk_{name}")
    )


def _adapter_types(*types: str) -> None:
    name = "ck_agent_versions_valid_adapter_type"
    op.drop_constraint(op.f(name), "agent_versions", type_="check")
    listed = ", ".join(f"'{t}'" for t in types)
    op.create_check_constraint(op.f(name), "agent_versions", f"adapter_type IN ({listed})")


def upgrade() -> None:
    _adapter_types("langgraph", "custom_python", "http", "sdk", "trace")

    _table(
        "knowledge_documents",
        *_ref("knowledge_documents", "project_id", "projects"),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        *_ref("knowledge_documents", "created_by", "users"),
        sa.CheckConstraint(
            "kind IN ('policy', 'procedure', 'regulation', 'technical')",
            name=op.f("ck_knowledge_documents_valid_kind"),
        ),
    )
    _table(
        "knowledge_chunks",
        *_ref("knowledge_chunks", "document_id", "knowledge_documents"),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("embedding", postgresql.JSONB(), nullable=True),
        sa.Column("embedding_model", sa.String(128), nullable=True),
        sa.UniqueConstraint("document_id", "ordinal", name="uq_knowledge_chunks_document_ordinal"),
    )
    op.create_index("ix_knowledge_chunks_document_id", "knowledge_chunks", ["document_id"])
    op.execute(
        "CREATE INDEX ix_knowledge_chunks_search ON knowledge_chunks "
        "USING gin (to_tsvector('english', text))"
    )
    _table(
        "ai_reports",
        *_ref("ai_reports", "project_id", "projects"),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("subject_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=False),
        sa.Column("model_name", sa.String(128), nullable=False),
        *_ref("ai_reports", "created_by", "users"),
        sa.CheckConstraint(
            "kind IN ('root_cause', 'test_drafts', 'release_narrative')",
            name=op.f("ck_ai_reports_valid_kind"),
        ),
    )
    op.create_index("ix_ai_reports_subject", "ai_reports", ["kind", "subject_id", "created_at"])
    _table(
        "release_decisions",
        *_ref("release_decisions", "release_assessment_id", "release_assessments"),
        *_ref("release_decisions", "agent_version_id", "agent_versions"),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        *_ref("release_decisions", "decided_by", "users"),
        sa.CheckConstraint(
            "decision IN ('approved', 'rejected')",
            name=op.f("ck_release_decisions_valid_decision"),
        ),
    )
    op.create_index(
        "ix_release_decisions_release_assessment_id",
        "release_decisions",
        ["release_assessment_id"],
    )
    _table(
        "otlp_spans",
        *_ref("otlp_spans", "project_id", "projects"),
        sa.Column("trace_id", sa.String(64), nullable=False),
        sa.Column("span_id", sa.String(32), nullable=False),
        sa.Column("span", postgresql.JSONB(), nullable=False),
        sa.UniqueConstraint("project_id", "trace_id", "span_id", name="uq_otlp_spans_trace_span"),
    )
    for table in _IMMUTABLE:
        op.execute(
            f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION prevent_immutable_record_mutation()"
        )


def downgrade() -> None:
    # Fails, on purpose, while versions of the new adapter types exist.
    for table in (
        "otlp_spans",
        "release_decisions",
        "ai_reports",
        "knowledge_chunks",
        "knowledge_documents",
    ):
        op.drop_table(table)
    _adapter_types("langgraph", "custom_python")
