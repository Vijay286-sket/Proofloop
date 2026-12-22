"""phase_8a_integrity_audit_fixes

Revision ID: 800e9d840187
Revises: feb0f32476f6
Create Date: 2026-12-20 21:21:17.184408

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "800e9d840187"
down_revision: str | Sequence[str] | None = "feb0f32476f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SUPERSEDES_TABLES: tuple[str, ...] = (
    "business_impacts",
    "transaction_impact_summaries",
    "evaluation_impact_summaries",
)


def upgrade() -> None:
    """Upgrade schema with Phase 8A integrity, backfill, and provenance fixes."""
    # 1. Backfill historical pre-Phase-8A BusinessImpact rows with calculation_status='unavailable'
    op.execute("ALTER TABLE business_impacts DISABLE TRIGGER trg_business_impacts_immutable;")
    op.execute(
        """
        UPDATE business_impacts
        SET impact_status = 'unknown'
        WHERE calculation_status = 'unavailable'
          AND impact_status = 'calculated';
        """
    )
    op.execute("ALTER TABLE business_impacts ENABLE TRIGGER trg_business_impacts_immutable;")

    # Remove the all-zero placeholder server_default for new BusinessImpact inserts
    op.alter_column("business_impacts", "snapshot_hash", server_default=None)

    # 2. Add supporting unique constraints before composite foreign keys
    op.create_unique_constraint(
        "uq_test_runs_id_scenario_version_id",
        "test_runs",
        ["id", "scenario_version_id"],
    )
    op.create_unique_constraint(
        "uq_business_impacts_group_id_id",
        "business_impacts",
        ["impact_group_id", "id"],
    )
    op.create_unique_constraint(
        "uq_tx_impact_summaries_id_run_key",
        "transaction_impact_summaries",
        ["id", "test_run_id", "transaction_key"],
    )
    op.create_unique_constraint(
        "uq_tx_impact_summaries_run_key_id",
        "transaction_impact_summaries",
        ["test_run_id", "transaction_key", "id"],
    )
    op.create_unique_constraint(
        "uq_eval_impact_summaries_eval_id_id",
        "evaluation_impact_summaries",
        ["evaluation_id", "id"],
    )
    op.create_unique_constraint(
        "uq_eval_impact_summaries_id_eval",
        "evaluation_impact_summaries",
        ["id", "evaluation_id"],
    )

    # 3. Strengthen BusinessImpactEvidence provenance references
    op.add_column(
        "business_impact_evidence",
        sa.Column("scenario_version_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "business_impact_evidence",
        sa.Column("policy_version_id", sa.UUID(), nullable=True),
    )
    op.execute(
        "ALTER TABLE business_impact_evidence DISABLE TRIGGER trg_business_impact_evidence_immutable;"
    )
    op.execute(
        """
        UPDATE business_impact_evidence
        SET scenario_version_id = source_id
        WHERE source_type = 'scenario_version' AND scenario_version_id IS NULL;
        """
    )
    op.execute(
        """
        UPDATE business_impact_evidence
        SET policy_version_id = source_id
        WHERE source_type = 'policy_version' AND policy_version_id IS NULL;
        """
    )
    op.execute(
        "ALTER TABLE business_impact_evidence ENABLE TRIGGER trg_business_impact_evidence_immutable;"
    )
    op.create_foreign_key(
        op.f("fk_business_impact_evidence_policy_version_id_policy_versions"),
        "business_impact_evidence",
        "policy_versions",
        ["policy_version_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_impact_evidence_run_scenario_ver",
        "business_impact_evidence",
        "test_runs",
        ["test_run_id", "scenario_version_id"],
        ["id", "scenario_version_id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "consistent_scenario_version_source",
        "business_impact_evidence",
        "source_type != 'scenario_version' OR "
        "(scenario_version_id IS NOT NULL AND source_id = scenario_version_id)",
    )
    op.create_check_constraint(
        "consistent_policy_version_source",
        "business_impact_evidence",
        "source_type != 'policy_version' OR "
        "(policy_version_id IS NOT NULL AND source_id = policy_version_id)",
    )

    # 4. Strengthen supersedes integrity across versioned tables
    op.drop_constraint(
        op.f("fk_business_impacts_supersedes_id_business_impacts"),
        "business_impacts",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_business_impacts_same_group_supersedes",
        "business_impacts",
        "business_impacts",
        ["impact_group_id", "supersedes_id"],
        ["impact_group_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "no_self_supersedes",
        "business_impacts",
        "supersedes_id IS NULL OR supersedes_id <> id",
    )

    op.drop_constraint(
        op.f("fk_transaction_impact_summaries_supersedes_id_transacti_0d14"),
        "transaction_impact_summaries",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_tx_impact_summaries_same_scope_supersedes",
        "transaction_impact_summaries",
        "transaction_impact_summaries",
        ["test_run_id", "transaction_key", "supersedes_id"],
        ["test_run_id", "transaction_key", "id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "no_self_supersedes",
        "transaction_impact_summaries",
        "supersedes_id IS NULL OR supersedes_id <> id",
    )

    op.drop_constraint(
        op.f("fk_evaluation_impact_summaries_supersedes_id_evaluation_01bd"),
        "evaluation_impact_summaries",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_eval_impact_summaries_same_eval_supersedes",
        "evaluation_impact_summaries",
        "evaluation_impact_summaries",
        ["evaluation_id", "supersedes_id"],
        ["evaluation_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "no_self_supersedes",
        "evaluation_impact_summaries",
        "supersedes_id IS NULL OR supersedes_id <> id",
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION enforce_supersedes_older_version()
        RETURNS trigger AS $$
        DECLARE
            superseded_ver integer;
        BEGIN
            IF NEW.supersedes_id IS NOT NULL AND NEW.supersedes_id <> NEW.id THEN
                EXECUTE format(
                    'SELECT version_number FROM %I.%I WHERE id = $1',
                    TG_TABLE_SCHEMA,
                    TG_TABLE_NAME
                ) INTO superseded_ver USING NEW.supersedes_id;

                IF superseded_ver IS NULL OR superseded_ver >= NEW.version_number THEN
                    RAISE EXCEPTION
                        'supersedes_id (%) must reference an older version_number (< %) in %',
                        NEW.supersedes_id, NEW.version_number, TG_TABLE_NAME;
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    for table_name in _SUPERSEDES_TABLES:
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_supersedes_older
            BEFORE INSERT ON {table_name}
            FOR EACH ROW
            EXECUTE FUNCTION enforce_supersedes_older_version();
            """
        )

    # 5. Strengthen ImpactSummaryHead integrity
    op.add_column(
        "impact_summary_heads",
        sa.Column("latest_transaction_summary_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "impact_summary_heads",
        sa.Column("latest_evaluation_summary_id", sa.UUID(), nullable=True),
    )
    op.execute(
        """
        UPDATE impact_summary_heads
        SET latest_transaction_summary_id = latest_summary_id
        WHERE summary_scope = 'transaction' AND latest_summary_id IS NOT NULL;
        """
    )
    op.execute(
        """
        UPDATE impact_summary_heads
        SET latest_evaluation_summary_id = latest_summary_id
        WHERE summary_scope = 'evaluation' AND latest_summary_id IS NOT NULL;
        """
    )
    op.create_foreign_key(
        "fk_impact_heads_tx_summary",
        "impact_summary_heads",
        "transaction_impact_summaries",
        ["latest_transaction_summary_id", "scope_id", "scope_key"],
        ["id", "test_run_id", "transaction_key"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_impact_heads_eval_summary",
        "impact_summary_heads",
        "evaluation_impact_summaries",
        ["latest_evaluation_summary_id", "scope_id"],
        ["id", "evaluation_id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "consistent_latest_summary_scope",
        "impact_summary_heads",
        "(latest_summary_id IS NULL AND latest_transaction_summary_id IS NULL "
        "AND latest_evaluation_summary_id IS NULL) OR "
        "(summary_scope = 'transaction' AND latest_transaction_summary_id IS NOT NULL "
        "AND latest_evaluation_summary_id IS NULL "
        "AND latest_summary_id = latest_transaction_summary_id) OR "
        "(summary_scope = 'evaluation' AND latest_evaluation_summary_id IS NOT NULL "
        "AND latest_transaction_summary_id IS NULL "
        "AND latest_summary_id = latest_evaluation_summary_id)",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        op.f("ck_impact_summary_heads_consistent_latest_summary_scope"),
        "impact_summary_heads",
        type_="check",
    )
    op.drop_constraint("fk_impact_heads_eval_summary", "impact_summary_heads", type_="foreignkey")
    op.drop_constraint("fk_impact_heads_tx_summary", "impact_summary_heads", type_="foreignkey")
    op.drop_column("impact_summary_heads", "latest_evaluation_summary_id")
    op.drop_column("impact_summary_heads", "latest_transaction_summary_id")

    for table_name in reversed(_SUPERSEDES_TABLES):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_supersedes_older ON {table_name};")
    op.execute("DROP FUNCTION IF EXISTS enforce_supersedes_older_version();")

    op.drop_constraint(
        op.f("ck_evaluation_impact_summaries_no_self_supersedes"),
        "evaluation_impact_summaries",
        type_="check",
    )
    op.drop_constraint(
        "fk_eval_impact_summaries_same_eval_supersedes",
        "evaluation_impact_summaries",
        type_="foreignkey",
    )
    op.create_foreign_key(
        op.f("fk_evaluation_impact_summaries_supersedes_id_evaluation_01bd"),
        "evaluation_impact_summaries",
        "evaluation_impact_summaries",
        ["supersedes_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.drop_constraint(
        op.f("ck_transaction_impact_summaries_no_self_supersedes"),
        "transaction_impact_summaries",
        type_="check",
    )
    op.drop_constraint(
        "fk_tx_impact_summaries_same_scope_supersedes",
        "transaction_impact_summaries",
        type_="foreignkey",
    )
    op.create_foreign_key(
        op.f("fk_transaction_impact_summaries_supersedes_id_transacti_0d14"),
        "transaction_impact_summaries",
        "transaction_impact_summaries",
        ["supersedes_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.drop_constraint(
        op.f("ck_business_impacts_no_self_supersedes"), "business_impacts", type_="check"
    )
    op.drop_constraint(
        "fk_business_impacts_same_group_supersedes",
        "business_impacts",
        type_="foreignkey",
    )
    op.create_foreign_key(
        op.f("fk_business_impacts_supersedes_id_business_impacts"),
        "business_impacts",
        "business_impacts",
        ["supersedes_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.drop_constraint(
        op.f("ck_business_impact_evidence_consistent_policy_version_source"),
        "business_impact_evidence",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_business_impact_evidence_consistent_scenario_version_source"),
        "business_impact_evidence",
        type_="check",
    )
    op.drop_constraint(
        "fk_impact_evidence_run_scenario_ver",
        "business_impact_evidence",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("fk_business_impact_evidence_policy_version_id_policy_versions"),
        "business_impact_evidence",
        type_="foreignkey",
    )
    op.drop_column("business_impact_evidence", "policy_version_id")
    op.drop_column("business_impact_evidence", "scenario_version_id")

    op.drop_constraint(
        "uq_eval_impact_summaries_id_eval",
        "evaluation_impact_summaries",
        type_="unique",
    )
    op.drop_constraint(
        "uq_eval_impact_summaries_eval_id_id",
        "evaluation_impact_summaries",
        type_="unique",
    )
    op.drop_constraint(
        "uq_tx_impact_summaries_run_key_id",
        "transaction_impact_summaries",
        type_="unique",
    )
    op.drop_constraint(
        "uq_tx_impact_summaries_id_run_key",
        "transaction_impact_summaries",
        type_="unique",
    )
    op.drop_constraint("uq_business_impacts_group_id_id", "business_impacts", type_="unique")
    op.drop_constraint("uq_test_runs_id_scenario_version_id", "test_runs", type_="unique")

    op.alter_column(
        "business_impacts",
        "snapshot_hash",
        server_default="0" * 64,
    )
