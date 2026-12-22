"""phase_9_release_assessment_versioning

Revision ID: aa199ae4b319
Revises: 800e9d840187
Create Date: 2026-12-20 22:06:17.373718

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "aa199ae4b319"
down_revision: str | Sequence[str] | None = "800e9d840187"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "release_assessments",
        sa.Column("version_number", sa.Integer(), server_default="1", nullable=False),
    )
    op.create_unique_constraint(
        "uq_release_assessments_agent_ver_version",
        "release_assessments",
        ["agent_version_id", "version_number"],
    )
    op.create_check_constraint(
        "positive_version_number",
        "release_assessments",
        "version_number >= 1",
    )
    op.drop_constraint(
        op.f("ck_release_assessments_valid_release_status"),
        "release_assessments",
        type_="check",
    )
    op.create_check_constraint(
        "valid_release_status",
        "release_assessments",
        "status IN ('ready', 'ready_with_conditions', 'not_recommended', 'insufficient_evidence')",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        op.f("ck_release_assessments_valid_release_status"),
        "release_assessments",
        type_="check",
    )
    op.create_check_constraint(
        "valid_release_status",
        "release_assessments",
        "status IN ('ready', 'ready_with_conditions', 'not_recommended')",
    )
    op.drop_constraint(
        op.f("ck_release_assessments_positive_version_number"),
        "release_assessments",
        type_="check",
    )
    op.drop_constraint(
        "uq_release_assessments_agent_ver_version",
        "release_assessments",
        type_="unique",
    )
    op.drop_column("release_assessments", "version_number")
