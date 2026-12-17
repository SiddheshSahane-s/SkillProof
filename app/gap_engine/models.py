"""SQLAlchemy models for the gap_engine module: jobs and job_skills."""

from datetime import datetime, timezone

from app.extensions import db


def _utcnow():
    return datetime.now(timezone.utc)


class Job(db.Model):
    """Job description record used for role skill demand extraction."""

    __tablename__ = "jobs"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(255), nullable=False, index=True)
    source = db.Column(db.String(120), nullable=True)
    raw_text = db.Column(db.Text, nullable=False)
    domain = db.Column(db.String(80), nullable=False, index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)


class JobSkill(db.Model):
    """Extracted skill demand mapping for a job description."""

    __tablename__ = "job_skills"

    job_id = db.Column(
        db.Integer,
        db.ForeignKey("jobs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    skill_id = db.Column(
        db.Integer,
        db.ForeignKey("skills.id", ondelete="CASCADE"),
        primary_key=True,
    )
    confidence = db.Column(db.Float, nullable=False, default=1.0)

    __table_args__ = (
        db.CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="ck_job_skills_confidence",
        ),
    )
