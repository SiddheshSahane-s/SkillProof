"""SQLAlchemy models for the evidence module."""

from datetime import datetime, timezone

from app.db_types import JSONVariant
from app.extensions import db

EVIDENCE_TYPES = ("github", "assessment", "certificate", "project")


def _utcnow():
    return datetime.now(timezone.utc)


class Evidence(db.Model):
    """Submitted skill proof (GitHub repo, assessment, certificate, or project)."""

    __tablename__ = "evidence"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    skill_id = db.Column(
        db.Integer,
        db.ForeignKey("skills.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    type = db.Column(db.String(32), nullable=False, index=True)
    payload = db.Column(JSONVariant, nullable=False, default=dict)
    accepted = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        db.CheckConstraint(
            "type IN ('github', 'assessment', 'certificate', 'project')",
            name="ck_evidence_type",
        ),
    )
