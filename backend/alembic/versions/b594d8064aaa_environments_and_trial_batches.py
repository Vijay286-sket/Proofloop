"""environments and trial batches

Revision ID: b594d8064aaa
Revises: aa199ae4b319
Create Date: 2026-12-22 19:32:35.080186

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b594d8064aaa"
down_revision: str | Sequence[str] | None = "aa199ae4b319"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_HAS_NEW_DATA = """
    SELECT EXISTS (SELECT 1 FROM environments)
        OR EXISTS (SELECT 1 FROM trial_batches)
        OR EXISTS (SELECT 1 FROM scenario_versions WHERE timeout_seconds IS NOT NULL)
        OR EXISTS (
            SELECT 1 FROM test_runs WHERE final_state IS NOT NULL OR invalid_reason IS NOT NULL
        )
        OR EXISTS (SELECT 1 FROM execution_events WHERE actor IS NOT NULL)
"""


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "environments",
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_environments_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_environments")),
        sa.UniqueConstraint("slug", name=op.f("uq_environments_slug")),
    )
    op.create_table(
        "environment_versions",
        sa.Column("environment_id", sa.UUID(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("entrypoint", sa.String(length=300), nullable=False),
        sa.Column("tools", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_hash", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "version_number >= 1", name=op.f("ck_environment_versions_positive_version_number")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_environment_versions_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["environment_id"],
            ["environments.id"],
            name=op.f("fk_environment_versions_environment_id_environments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_environment_versions")),
        sa.UniqueConstraint(
            "environment_id", "version_number", name="uq_environment_versions_environment_version"
        ),
    )
    op.create_table(
        "trial_batches",
        sa.Column("agent_version_id", sa.UUID(), nullable=False),
        sa.Column("scenario_version_id", sa.UUID(), nullable=False),
        sa.Column("planned_trials", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("release_assessment_id", sa.UUID(), nullable=True),
        sa.Column("triggered_by", sa.UUID(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'stopped')",
            name=op.f("ck_trial_batches_valid_status"),
        ),
        sa.CheckConstraint(
            "planned_trials BETWEEN 1 AND 100", name=op.f("ck_trial_batches_valid_planned_trials")
        ),
        sa.ForeignKeyConstraint(
            ["agent_version_id"],
            ["agent_versions.id"],
            name=op.f("fk_trial_batches_agent_version_id_agent_versions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["release_assessment_id"],
            ["release_assessments.id"],
            name=op.f("fk_trial_batches_release_assessment_id_release_assessments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_version_id"],
            ["scenario_versions.id"],
            name=op.f("fk_trial_batches_scenario_version_id_scenario_versions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["triggered_by"],
            ["users.id"],
            name=op.f("fk_trial_batches_triggered_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trial_batches")),
    )
    op.add_column("execution_events", sa.Column("actor", sa.String(length=100), nullable=True))
    op.add_column(
        "scenario_versions", sa.Column("environment_version_id", sa.UUID(), nullable=True)
    )
    op.add_column("scenario_versions", sa.Column("timeout_seconds", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_scenario_versions_environment_version",
        "scenario_versions",
        "environment_versions",
        ["environment_version_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.add_column("test_runs", sa.Column("batch_id", sa.UUID(), nullable=True))
    op.add_column("test_runs", sa.Column("trial_number", sa.Integer(), nullable=True))
    op.add_column(
        "test_runs",
        sa.Column("final_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("test_runs", sa.Column("invalid_reason", sa.String(length=200), nullable=True))
    op.create_unique_constraint(
        "uq_test_runs_batch_trial", "test_runs", ["batch_id", "trial_number"]
    )
    op.create_foreign_key(
        op.f("fk_test_runs_batch_id_trial_batches"),
        "test_runs",
        "trial_batches",
        ["batch_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "valid_timeout_seconds", "scenario_versions", "timeout_seconds BETWEEN 1 AND 600"
    )
    op.create_check_constraint(
        "trial_number_with_batch", "test_runs", "(batch_id IS NULL) = (trial_number IS NULL)"
    )
    op.execute(
        """
        CREATE TRIGGER trg_environment_versions_immutable
        BEFORE UPDATE OR DELETE ON environment_versions
        FOR EACH ROW
        EXECUTE FUNCTION prevent_immutable_record_mutation();
        """
    )


def downgrade() -> None:
    """Downgrade schema, unless that would delete recorded evidence."""
    if op.get_bind().scalar(sa.text(_HAS_NEW_DATA)):
        raise RuntimeError(
            "Refusing to downgrade: environments, trials or run evidence would be deleted. "
            "Export and remove them first."
        )
    op.drop_constraint("trial_number_with_batch", "test_runs", type_="check")
    op.drop_constraint("valid_timeout_seconds", "scenario_versions", type_="check")
    op.drop_constraint(op.f("fk_test_runs_batch_id_trial_batches"), "test_runs", type_="foreignkey")
    op.drop_constraint("uq_test_runs_batch_trial", "test_runs", type_="unique")
    op.drop_column("test_runs", "invalid_reason")
    op.drop_column("test_runs", "final_state")
    op.drop_column("test_runs", "trial_number")
    op.drop_column("test_runs", "batch_id")
    op.drop_constraint(
        "fk_scenario_versions_environment_version", "scenario_versions", type_="foreignkey"
    )
    op.drop_column("scenario_versions", "timeout_seconds")
    op.drop_column("scenario_versions", "environment_version_id")
    op.drop_column("execution_events", "actor")
    op.drop_table("trial_batches")
    op.drop_table("environment_versions")
    op.drop_table("environments")
