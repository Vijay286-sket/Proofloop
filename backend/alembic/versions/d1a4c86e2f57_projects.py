"""projects, members and api keys

Revision ID: d1a4c86e2f57
Revises: c7d2f1a90b3e
Create Date: 2026-12-22 21:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d1a4c86e2f57"
down_revision: str | Sequence[str] | None = "c7d2f1a90b3e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFAULT_PROJECT = "00000000-0000-4000-8000-000000000001"
OWNED = {"agents": "slug", "scenarios": "slug", "environments": "slug", "policies": "code"}

UUID = postgresql.UUID(as_uuid=True)


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    """Upgrade schema. Everything that exists moves into one default project."""
    op.create_table(
        "projects",
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("allow_local_code", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("id", UUID, nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_projects")),
        sa.UniqueConstraint("slug", name=op.f("uq_projects_slug")),
    )
    op.execute(
        "INSERT INTO projects (id, slug, name, allow_local_code) "
        f"VALUES ('{DEFAULT_PROJECT}', 'default', 'Default project', true)"
    )
    op.create_table(
        "project_members",
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("role", sa.String(length=32), nullable=True),
        _created_at(),
        sa.CheckConstraint(
            "role IN ('admin', 'engineer', 'stakeholder', 'viewer')",
            name=op.f("ck_project_members_valid_role"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_project_members_project_id_projects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_project_members_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("project_id", "user_id", name=op.f("pk_project_members")),
    )
    op.create_index(op.f("ix_project_members_user_id"), "project_members", ["user_id"])
    op.execute(
        "INSERT INTO project_members (project_id, user_id) "
        f"SELECT '{DEFAULT_PROJECT}', id FROM users"
    )
    op.create_table(
        "api_keys",
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("prefix", sa.String(length=16), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("created_by", UUID, nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", UUID, nullable=False),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_api_keys_project_id_projects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_api_keys_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_keys")),
        sa.UniqueConstraint("key_hash", name=op.f("uq_api_keys_key_hash")),
    )
    for table, name in OWNED.items():
        op.add_column(
            table, sa.Column("project_id", UUID, nullable=False, server_default=DEFAULT_PROJECT)
        )
        # From now on the application must say which project.
        op.alter_column(table, "project_id", server_default=None)
        op.create_foreign_key(
            op.f(f"fk_{table}_project_id_projects"),
            table,
            "projects",
            ["project_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.drop_constraint(f"uq_{table}_{name}", table, type_="unique")
        op.create_unique_constraint(f"uq_{table}_project_{name}", table, ["project_id", name])


def downgrade() -> None:
    """Downgrade schema, unless that would mix the data of several projects."""
    count = op.get_bind().scalar(sa.text("SELECT count(*) FROM projects"))
    if count > 1:
        raise RuntimeError("Refusing to downgrade: data of several projects would be mixed.")
    for table, name in OWNED.items():
        op.drop_constraint(f"uq_{table}_project_{name}", table, type_="unique")
        op.create_unique_constraint(f"uq_{table}_{name}", table, [name])
        op.drop_constraint(f"fk_{table}_project_id_projects", table, type_="foreignkey")
        op.drop_column(table, "project_id")
    op.drop_table("api_keys")
    op.drop_table("project_members")
    op.drop_table("projects")
