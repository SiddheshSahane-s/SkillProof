"""SQLAlchemy models for the scoring module (append-only points ledger)."""

from datetime import datetime, timezone

from app.db_types import JSONVariant
from app.extensions import db


def _utcnow():
    return datetime.now(timezone.utc)


class PointsLedger(db.Model):
    """Immutable append-only ledger of skill points awarded from accepted evidence."""

    __tablename__ = "points_ledger"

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
    evidence_id = db.Column(
        db.Integer,
        db.ForeignKey("evidence.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    points = db.Column(db.Float, nullable=False)
    factors = db.Column(JSONVariant, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
