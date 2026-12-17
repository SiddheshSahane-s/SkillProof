"""SQLAlchemy models for the passport module."""

from datetime import datetime, timezone

from app.db_types import JSONVariant
from app.extensions import db


def _utcnow():
    return datetime.now(timezone.utc)


class Passport(db.Model):
    """Signed job-specific Skill Passport with student-controlled hidden items."""

    __tablename__ = "passports"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    job_ref = db.Column(db.String(255), nullable=False)
    token = db.Column(db.String(512), unique=True, nullable=False, index=True)
    hidden_items = db.Column(JSONVariant, nullable=False, default=list)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
