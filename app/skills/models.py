"""SQLAlchemy models for the skills module: skills, aliases, prerequisites, user_skills."""

from datetime import datetime, timezone

from app.db_types import EmbeddingVector
from app.extensions import db

SKILL_STATUSES = ("unverified", "tested", "evidence_backed", "fully_verified")


def _utcnow():
    return datetime.now(timezone.utc)


class Skill(db.Model):
    """Canonical skill node in the SkillProof ontology."""

    __tablename__ = "skills"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False, index=True)
    domain = db.Column(db.String(80), nullable=False, index=True)
    embedding = db.Column(EmbeddingVector(384), nullable=True)

    aliases = db.relationship(
        "SkillAlias",
        back_populates="skill",
        cascade="all, delete-orphan",
    )


class SkillAlias(db.Model):
    """Alternative names/abbreviations mapped to a canonical skill."""

    __tablename__ = "skill_aliases"

    id = db.Column(db.Integer, primary_key=True)
    skill_id = db.Column(
        db.Integer,
        db.ForeignKey("skills.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    alias = db.Column(db.String(120), nullable=False, index=True)

    __table_args__ = (
        db.UniqueConstraint("skill_id", "alias", name="uq_skill_aliases_skill_alias"),
    )

    skill = db.relationship("Skill", back_populates="aliases")


class SkillPrerequisite(db.Model):
    """Directed prerequisite edge: skill_id requires prerequisite_id."""

    __tablename__ = "skill_prerequisites"

    skill_id = db.Column(
        db.Integer,
        db.ForeignKey("skills.id", ondelete="CASCADE"),
        primary_key=True,
    )
    prerequisite_id = db.Column(
        db.Integer,
        db.ForeignKey("skills.id", ondelete="CASCADE"),
        primary_key=True,
    )

    __table_args__ = (
        db.CheckConstraint(
            "skill_id != prerequisite_id",
            name="ck_skill_prerequisites_not_self",
        ),
    )


class UserSkill(db.Model):
    """Verification state of a user's skill."""

    __tablename__ = "user_skills"

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    skill_id = db.Column(
        db.Integer,
        db.ForeignKey("skills.id", ondelete="CASCADE"),
        primary_key=True,
    )
    status = db.Column(db.String(32), nullable=False, default="unverified", index=True)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
    )

    __table_args__ = (
        db.CheckConstraint(
            "status IN ('unverified', 'tested', 'evidence_backed', 'fully_verified')",
            name="ck_user_skills_status",
        ),
    )
