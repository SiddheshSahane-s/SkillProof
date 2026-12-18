"""Bind college_admin accounts to a single dedicated college record.

Revision ID: 0003_college_admin_binding
Revises: 0002_profile_settings_fields
Create Date: 2026-12-19 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0003_college_admin_binding"
down_revision = "0002_profile_settings_fields"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column("college_id", sa.Integer(), nullable=True),
    )
    op.create_index("ix_users_college_id", "users", ["college_id"], unique=False)
    op.create_foreign_key(
        "fk_users_college_id_colleges",
        "users",
        "colleges",
        ["college_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade():
    op.drop_constraint("fk_users_college_id_colleges", "users", type_="foreignkey")
    op.drop_index("ix_users_college_id", table_name="users")
    op.drop_column("users", "college_id")
