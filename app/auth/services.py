"""Business logic for authentication, roles, college linking, and onboarding."""

from urllib.parse import urlparse

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from sqlalchemy import func

from app.auth.models import ACCOUNT_TYPES, College, ROLE_CHOICES, StudentProfile, User
from app.extensions import db

_password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2."""
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash."""
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def normalize_city_state_location(raw_location: str | None) -> str | None:
    """Normalize self-declared location to city/state granularity."""
    if not raw_location:
        return None
    cleaned = ", ".join(part.strip() for part in raw_location.split(",") if part.strip())
    return cleaned[:255] if cleaned else None


def _get_or_create_college(college_name: str | None) -> College | None:
    """Find an existing college by name or create an unjoined college record."""
    if not college_name:
        return None
    cleaned = college_name.strip()
    if not cleaned:
        return None

    existing = College.query.filter(
        func.lower(College.name) == cleaned.lower()
    ).first()
    if existing is not None:
        return existing

    college = College(name=cleaned[:255], joined=False, min_group_size=5)
    db.session.add(college)
    db.session.flush()
    return college


def register_user(
    *,
    email: str,
    password: str,
    role: str = "student",
    student_type: str = "independent",
    college_name: str | None = None,
    city_or_state: str | None = None,
    username: str | None = None,
) -> tuple[User | None, str | None]:
    """Create a new user and, for students, an optional-college StudentProfile."""
    normalized_email = email.strip().lower()
    if role not in ROLE_CHOICES:
        return None, "Invalid account role selected."

    if User.query.filter_by(email=normalized_email).first() is not None:
        return None, "An account with this email already exists."

    cleaned_username = username.strip() if username and username.strip() else None
    if cleaned_username:
        if StudentProfile.query.filter_by(username=cleaned_username).first() is not None:
            return None, "That public handle is already taken."

    user = User(
        email=normalized_email,
        password_hash=hash_password(password),
        role=role,
    )
    db.session.add(user)
    db.session.flush()

    if role == "student":
        account_type = student_type if student_type in ACCOUNT_TYPES else "independent"
        college = _get_or_create_college(college_name)
        if college is not None and account_type == "independent":
            # Optional college link allowed, or keep independent if college not linked.
            pass

        location = normalize_city_state_location(city_or_state)
        profile = StudentProfile(
            user_id=user.id,
            account_type=account_type,
            college_id=college.id if college else None,
            location=location,
            location_source="self_declared",
            leaderboard_opt_in=False,
            username=cleaned_username,
        )
        db.session.add(profile)

    db.session.commit()
    return user, None


def authenticate_user(email: str, password: str) -> User | None:
    """Return the authenticated User if email and password match, else None."""
    normalized_email = email.strip().lower()
    user = User.query.filter_by(email=normalized_email).first()
    if user is None:
        return None
    if not verify_password(user.password_hash, password):
        return None
    return user


def get_student_onboarding_status(user: User) -> dict:
    """Build display-ready onboarding, college verification, and location trust data."""
    profile = user.student_profile
    if profile is None:
        return {
            "account_type": "independent",
            "college_name": None,
            "college_joined": False,
            "college_verification_label": "Independent learner (no college linked)",
            "location": None,
            "location_source": "self_declared",
            "location_trust_note": "No location set",
        }

    college = profile.college
    if college is None:
        college_label = "Independent learner (no college linked)"
        college_joined = False
        college_name = None
    elif college.joined:
        college_label = "Verified by college"
        college_joined = True
        college_name = college.name
    else:
        college_label = "Not verified by college"
        college_joined = False
        college_name = college.name

    if profile.location:
        if profile.location_source == "verified":
            location_note = "Verified location"
        else:
            location_note = "Self-declared (city/state level only · low trust)"
    else:
        location_note = "No location set"

    return {
        "account_type": profile.account_type,
        "college_name": college_name,
        "college_joined": college_joined,
        "college_verification_label": college_label,
        "location": profile.location,
        "location_source": profile.location_source,
        "location_trust_note": location_note,
    }


def update_student_onboarding(
    user: User,
    *,
    student_type: str,
    college_name: str | None = None,
    city_or_state: str | None = None,
) -> StudentProfile:
    """Update a student's learner type, optional college link, and city/state location."""
    profile = user.student_profile
    if profile is None:
        profile = StudentProfile(user_id=user.id)
        db.session.add(profile)

    profile.account_type = student_type if student_type in ACCOUNT_TYPES else "independent"
    college = _get_or_create_college(college_name)
    profile.college_id = college.id if college else None
    profile.location = normalize_city_state_location(city_or_state)
    profile.location_source = "self_declared"
    db.session.commit()
    return profile


def is_safe_next_url(target: str | None) -> bool:
    """Allow only relative internal redirect URLs."""
    if not target:
        return False
    parsed = urlparse(target)
    return parsed.scheme == "" and parsed.netloc == "" and target.startswith("/") and not target.startswith("//")


def get_post_login_endpoint(user: User) -> str:
    """Return the default landing endpoint name for the user's role."""
    mapping = {
        "student": "skills.student_dashboard",
        "recruiter": "recruiter.search",
        "college_admin": "analytics.college_dashboard",
    }
    return mapping.get(user.role, "index")
