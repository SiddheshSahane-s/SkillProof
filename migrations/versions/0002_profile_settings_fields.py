"""Add profile settings fields (full_name, avatar, bio, state, district, area, links).

Revision ID: 0002_profile_settings_fields
Revises: 0001_initial_schema
Create Date: 2026-12-17 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0002_profile_settings_fields"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "student_profiles",
        sa.Column("full_name", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "student_profiles",
        sa.Column("avatar_filename", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "student_profiles",
        sa.Column("bio", sa.Text(), nullable=True),
    )
    op.add_column(
        "student_profiles",
        sa.Column(
            "state",
            sa.String(length=80),
            nullable=False,
            server_default="Maharashtra",
        ),
    )
    op.add_column(
        "student_profiles",
        sa.Column(
            "district",
            sa.String(length=80),
            nullable=False,
            server_default="Pune",
        ),
    )
    op.add_column(
        "student_profiles",
        sa.Column("area", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "student_profiles",
        sa.Column("github_username", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "student_profiles",
        sa.Column("linkedin_url", sa.String(length=255), nullable=True),
    )


def downgrade():
    op.drop_column("student_profiles", "linkedin_url")
    op.drop_column("student_profiles", "github_username")
    op.drop_column("student_profiles", "area")
    op.drop_column("student_profiles", "district")
    op.drop_column("student_profiles", "state")
    op.drop_column("student_profiles", "bio")
    op.drop_column("student_profiles", "avatar_filename")
    op.drop_column("student_profiles", "full_name")
