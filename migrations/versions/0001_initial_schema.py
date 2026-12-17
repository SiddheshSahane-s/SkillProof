"""Initial SkillProof schema with pgvector and all 14 domain tables.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-13 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

from app.db_types import EmbeddingVector, JSONVariant

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "role IN ('student', 'recruiter', 'college_admin')",
            name="ck_users_role",
        ),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_index("ix_users_role", "users", ["role"], unique=False)

    op.create_table(
        "colleges",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False, unique=True),
        sa.Column("joined", sa.Boolean(), nullable=False),
        sa.Column("min_group_size", sa.Integer(), nullable=False),
        sa.CheckConstraint("min_group_size >= 1", name="ck_colleges_min_group_size"),
    )

    op.create_table(
        "student_profiles",
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("account_type", sa.String(length=32), nullable=False),
        sa.Column(
            "college_id",
            sa.Integer(),
            sa.ForeignKey("colleges.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("location", sa.String(length=255), nullable=True),
        sa.Column("location_source", sa.String(length=32), nullable=False),
        sa.Column("leaderboard_opt_in", sa.Boolean(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=True, unique=True),
        sa.CheckConstraint(
            "account_type IN ('college', 'independent')",
            name="ck_student_profiles_account_type",
        ),
        sa.CheckConstraint(
            "location_source IN ('verified', 'self_declared')",
            name="ck_student_profiles_location_source",
        ),
    )
    op.create_index(
        "ix_student_profiles_college_id",
        "student_profiles",
        ["college_id"],
        unique=False,
    )

    op.create_table(
        "skills",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("domain", sa.String(length=80), nullable=False),
        sa.Column("embedding", EmbeddingVector(384), nullable=True),
    )
    op.create_index("ix_skills_name", "skills", ["name"], unique=True)
    op.create_index("ix_skills_domain", "skills", ["domain"], unique=False)

    op.create_table(
        "skill_aliases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "skill_id",
            sa.Integer(),
            sa.ForeignKey("skills.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("alias", sa.String(length=120), nullable=False),
        sa.UniqueConstraint("skill_id", "alias", name="uq_skill_aliases_skill_alias"),
    )
    op.create_index(
        "ix_skill_aliases_skill_id", "skill_aliases", ["skill_id"], unique=False
    )
    op.create_index("ix_skill_aliases_alias", "skill_aliases", ["alias"], unique=False)

    op.create_table(
        "skill_prerequisites",
        sa.Column(
            "skill_id",
            sa.Integer(),
            sa.ForeignKey("skills.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "prerequisite_id",
            sa.Integer(),
            sa.ForeignKey("skills.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.CheckConstraint(
            "skill_id != prerequisite_id",
            name="ck_skill_prerequisites_not_self",
        ),
    )

    op.create_table(
        "user_skills",
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "skill_id",
            sa.Integer(),
            sa.ForeignKey("skills.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('unverified', 'tested', 'evidence_backed', 'fully_verified')",
            name="ck_user_skills_status",
        ),
    )
    op.create_index("ix_user_skills_status", "user_skills", ["status"], unique=False)

    op.create_table(
        "evidence",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "skill_id",
            sa.Integer(),
            sa.ForeignKey("skills.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("payload", JSONVariant, nullable=False),
        sa.Column("accepted", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "type IN ('github', 'assessment', 'certificate', 'project')",
            name="ck_evidence_type",
        ),
    )
    op.create_index("ix_evidence_user_id", "evidence", ["user_id"], unique=False)
    op.create_index("ix_evidence_skill_id", "evidence", ["skill_id"], unique=False)
    op.create_index("ix_evidence_type", "evidence", ["type"], unique=False)

    op.create_table(
        "integrity_flags",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "evidence_id",
            sa.Integer(),
            sa.ForeignKey("evidence.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("check_type", sa.String(length=64), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("details", JSONVariant, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="ck_integrity_flags_confidence",
        ),
    )
    op.create_index(
        "ix_integrity_flags_evidence_id",
        "integrity_flags",
        ["evidence_id"],
        unique=False,
    )
    op.create_index(
        "ix_integrity_flags_check_type",
        "integrity_flags",
        ["check_type"],
        unique=False,
    )

    op.create_table(
        "points_ledger",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "skill_id",
            sa.Integer(),
            sa.ForeignKey("skills.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "evidence_id",
            sa.Integer(),
            sa.ForeignKey("evidence.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("points", sa.Float(), nullable=False),
        sa.Column("factors", JSONVariant, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_points_ledger_user_id", "points_ledger", ["user_id"], unique=False
    )
    op.create_index(
        "ix_points_ledger_skill_id", "points_ledger", ["skill_id"], unique=False
    )
    op.create_index(
        "ix_points_ledger_evidence_id", "points_ledger", ["evidence_id"], unique=False
    )

    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("source", sa.String(length=120), nullable=True),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("domain", sa.String(length=80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_jobs_title", "jobs", ["title"], unique=False)
    op.create_index("ix_jobs_domain", "jobs", ["domain"], unique=False)

    op.create_table(
        "job_skills",
        sa.Column(
            "job_id",
            sa.Integer(),
            sa.ForeignKey("jobs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "skill_id",
            sa.Integer(),
            sa.ForeignKey("skills.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="ck_job_skills_confidence",
        ),
    )

    op.create_table(
        "passports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("job_ref", sa.String(length=255), nullable=False),
        sa.Column("token", sa.String(length=512), nullable=False),
        sa.Column("hidden_items", JSONVariant, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_passports_user_id", "passports", ["user_id"], unique=False)
    op.create_index("ix_passports_token", "passports", ["token"], unique=True)

    op.create_table(
        "contact_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "recruiter_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "student_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'declined')",
            name="ck_contact_requests_status",
        ),
    )
    op.create_index(
        "ix_contact_requests_recruiter_id",
        "contact_requests",
        ["recruiter_id"],
        unique=False,
    )
    op.create_index(
        "ix_contact_requests_student_id",
        "contact_requests",
        ["student_id"],
        unique=False,
    )
    op.create_index(
        "ix_contact_requests_status", "contact_requests", ["status"], unique=False
    )


def downgrade():
    op.drop_index("ix_contact_requests_status", table_name="contact_requests")
    op.drop_index("ix_contact_requests_student_id", table_name="contact_requests")
    op.drop_index("ix_contact_requests_recruiter_id", table_name="contact_requests")
    op.drop_table("contact_requests")

    op.drop_index("ix_passports_token", table_name="passports")
    op.drop_index("ix_passports_user_id", table_name="passports")
    op.drop_table("passports")

    op.drop_table("job_skills")

    op.drop_index("ix_jobs_domain", table_name="jobs")
    op.drop_index("ix_jobs_title", table_name="jobs")
    op.drop_table("jobs")

    op.drop_index("ix_points_ledger_evidence_id", table_name="points_ledger")
    op.drop_index("ix_points_ledger_skill_id", table_name="points_ledger")
    op.drop_index("ix_points_ledger_user_id", table_name="points_ledger")
    op.drop_table("points_ledger")

    op.drop_index("ix_integrity_flags_check_type", table_name="integrity_flags")
    op.drop_index("ix_integrity_flags_evidence_id", table_name="integrity_flags")
    op.drop_table("integrity_flags")

    op.drop_index("ix_evidence_type", table_name="evidence")
    op.drop_index("ix_evidence_skill_id", table_name="evidence")
    op.drop_index("ix_evidence_user_id", table_name="evidence")
    op.drop_table("evidence")

    op.drop_index("ix_user_skills_status", table_name="user_skills")
    op.drop_table("user_skills")

    op.drop_table("skill_prerequisites")

    op.drop_index("ix_skill_aliases_alias", table_name="skill_aliases")
    op.drop_index("ix_skill_aliases_skill_id", table_name="skill_aliases")
    op.drop_table("skill_aliases")

    op.drop_index("ix_skills_domain", table_name="skills")
    op.drop_index("ix_skills_name", table_name="skills")
    op.drop_table("skills")

    op.drop_index("ix_student_profiles_college_id", table_name="student_profiles")
    op.drop_table("student_profiles")

    op.drop_table("colleges")

    op.drop_index("ix_users_role", table_name="users")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
