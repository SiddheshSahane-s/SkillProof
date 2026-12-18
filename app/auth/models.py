"""SQLAlchemy models for the auth module: users, colleges, student_profiles."""

from datetime import datetime, timezone

from flask_login import UserMixin

from app.extensions import db

ROLE_CHOICES = ("student", "recruiter", "college_admin")
ACCOUNT_TYPES = ("college", "independent")
LOCATION_SOURCES = ("verified", "self_declared")


def _utcnow():
    return datetime.now(timezone.utc)


class User(UserMixin, db.Model):
    """Core user account supporting student, recruiter, and college_admin roles."""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(32), nullable=False, default="student", index=True)
    college_id = db.Column(
        db.Integer,
        db.ForeignKey("colleges.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        db.CheckConstraint(
            "role IN ('student', 'recruiter', 'college_admin')",
            name="ck_users_role",
        ),
    )

    student_profile = db.relationship(
        "StudentProfile",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )
    administered_college = db.relationship(
        "College",
        foreign_keys=[college_id],
        back_populates="admins",
    )


class College(db.Model):
    """Optional college record for linked students and aggregate analytics."""

    __tablename__ = "colleges"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), unique=True, nullable=False)
    joined = db.Column(db.Boolean, nullable=False, default=False)
    min_group_size = db.Column(db.Integer, nullable=False, default=5)

    __table_args__ = (
        db.CheckConstraint("min_group_size >= 1", name="ck_colleges_min_group_size"),
    )

    students = db.relationship("StudentProfile", back_populates="college")
    admins = db.relationship(
        "User",
        foreign_keys=[User.college_id],
        back_populates="administered_college",
    )


class StudentProfile(db.Model):
    """Student-specific profile; independent of any college requirement."""

    __tablename__ = "student_profiles"

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    account_type = db.Column(db.String(32), nullable=False, default="independent")
    college_id = db.Column(
        db.Integer,
        db.ForeignKey("colleges.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    full_name = db.Column(db.String(120), nullable=True)
    avatar_filename = db.Column(db.String(255), nullable=True)
    bio = db.Column(db.Text, nullable=True)
    state = db.Column(db.String(80), nullable=False, default="Maharashtra")
    district = db.Column(db.String(80), nullable=False, default="Pune")
    area = db.Column(db.String(120), nullable=True)
    location = db.Column(db.String(255), nullable=True)
    location_source = db.Column(db.String(32), nullable=False, default="self_declared")
    leaderboard_opt_in = db.Column(db.Boolean, nullable=False, default=False)
    username = db.Column(db.String(64), unique=True, nullable=True)
    github_username = db.Column(db.String(120), nullable=True)
    linkedin_url = db.Column(db.String(255), nullable=True)

    __table_args__ = (
        db.CheckConstraint(
            "account_type IN ('college', 'independent')",
            name="ck_student_profiles_account_type",
        ),
        db.CheckConstraint(
            "location_source IN ('verified', 'self_declared')",
            name="ck_student_profiles_location_source",
        ),
    )

    user = db.relationship("User", back_populates="student_profile")
    college = db.relationship("College", back_populates="students")
