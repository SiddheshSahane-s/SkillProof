"""SQLAlchemy models for the recruiter module: contact_requests."""

from datetime import datetime, timezone

from app.extensions import db

CONTACT_REQUEST_STATUSES = ("pending", "accepted", "declined")


def _utcnow():
    return datetime.now(timezone.utc)


class ContactRequest(db.Model):
    """Consent-gated recruiter outreach request to a student."""

    __tablename__ = "contact_requests"

    id = db.Column(db.Integer, primary_key=True)
    recruiter_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    student_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status = db.Column(db.String(32), nullable=False, default="pending", index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
    )

    __table_args__ = (
        db.CheckConstraint(
            "status IN ('pending', 'accepted', 'declined')",
            name="ck_contact_requests_status",
        ),
    )
