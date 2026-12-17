"""SQLAlchemy models for the integrity module."""

from datetime import datetime, timezone

from app.db_types import JSONVariant
from app.extensions import db


def _utcnow():
    return datetime.now(timezone.utc)


class IntegrityFlag(db.Model):
    """Integrity signal attached to evidence; never punitive."""

    __tablename__ = "integrity_flags"

    id = db.Column(db.Integer, primary_key=True)
    evidence_id = db.Column(
        db.Integer,
        db.ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    check_type = db.Column(db.String(64), nullable=False, index=True)
    confidence = db.Column(db.Float, nullable=False)
    details = db.Column(JSONVariant, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        db.CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="ck_integrity_flags_confidence",
        ),
    )
