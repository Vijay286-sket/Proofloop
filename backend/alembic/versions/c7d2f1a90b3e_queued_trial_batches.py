"""queued trial batches

Revision ID: c7d2f1a90b3e
Revises: b594d8064aaa
Create Date: 2026-12-22 20:45:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7d2f1a90b3e"
down_revision: str | Sequence[str] | None = "b594d8064aaa"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("trial_batches", sa.Column("min_valid_trials", sa.Integer(), nullable=True))
    op.add_column(
        "trial_batches",
        sa.Column("stop_requested", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column("trial_batches", sa.Column("stop_reason", sa.String(length=300), nullable=True))
    op.drop_constraint("valid_status", "trial_batches", type_="check")
    op.create_check_constraint(
        "valid_status", "trial_batches", "status IN ('queued', 'running', 'completed', 'stopped')"
    )
    op.create_check_constraint(
        "valid_min_valid_trials", "trial_batches", "min_valid_trials BETWEEN 1 AND planned_trials"
    )


def downgrade() -> None:
    """Downgrade schema, unless that would lose waiting batches or recorded reasons."""
    has_new_data = (
        "SELECT EXISTS (SELECT 1 FROM trial_batches WHERE status = 'queued' "
        "OR stop_reason IS NOT NULL OR min_valid_trials IS NOT NULL)"
    )
    if op.get_bind().scalar(sa.text(has_new_data)):
        raise RuntimeError(
            "Refusing to downgrade: queued batches or their stop reasons would be lost."
        )
    op.drop_constraint("valid_min_valid_trials", "trial_batches", type_="check")
    op.drop_constraint("valid_status", "trial_batches", type_="check")
    op.create_check_constraint(
        "valid_status", "trial_batches", "status IN ('running', 'completed', 'stopped')"
    )
    op.drop_column("trial_batches", "stop_reason")
    op.drop_column("trial_batches", "stop_requested")
    op.drop_column("trial_batches", "min_valid_trials")
