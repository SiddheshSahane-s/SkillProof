"""Business logic for authentication, roles, college linking, and profile settings."""

import hashlib
import re
from pathlib import Path
from urllib.parse import urlparse

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from sqlalchemy import func
from werkzeug.utils import secure_filename

from app.auth.models import ACCOUNT_TYPES, College, ROLE_CHOICES, StudentProfile, User
from app.extensions import db
from app.locations import DEFAULT_DISTRICT, DEFAULT_STATE, PUNE_AREAS

_password_hasher = PasswordHasher()

ALLOWED_AVATAR_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_AVATAR_BYTES = 5 * 1024 * 1024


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
    """Normalize location string cleanly."""
    if not raw_location:
        return None
    cleaned = ", ".join(part.strip() for part in raw_location.split(",") if part.strip())
    return cleaned[:255] if cleaned else None


def _build_location_string(
    *,
    area: str | None = None,
    district: str | None = None,
    state: str | None = None,
    city_or_state: str | None = None,
) -> tuple[str | None, str, str, str | None]:
    clean_state = (state or "").strip() or DEFAULT_STATE
    clean_district = (district or "").strip() or DEFAULT_DISTRICT
    clean_area = (area or "").strip() or None
    if clean_area:
        composed = f"{clean_area}, {clean_district}, {clean_state}"
        return composed, clean_state, clean_district, clean_area

    fallback = normalize_city_state_location(city_or_state)
    if fallback:
        parts = [p.strip() for p in fallback.split(",") if p.strip()]
        if len(parts) == 1 and parts[0] in PUNE_AREAS:
            clean_area = parts[0]
        return fallback, clean_state, clean_district, clean_area

    return f"{clean_district}, {clean_state}", clean_state, clean_district, None


def _generate_unique_username(email: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9_]+", "_", email.split("@", 1)[0]).strip("_") or "learner"
    base = base[:50]
    candidate = base
    suffix = 1
    while StudentProfile.query.filter_by(username=candidate).first() is not None:
        candidate = f"{base}_{suffix}"
        suffix += 1
    return candidate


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


def _validate_avatar_magic_bytes(raw_bytes: bytes, ext: str) -> bool:
    if ext == ".png":
        return raw_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return raw_bytes.startswith(b"\xff\xd8\xff")
    if ext == ".webp":
        return raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP"
    return False


def save_profile_avatar(
    user_id: int,
    file_storage,
    *,
    upload_root: Path | str,
) -> tuple[str | None, str | None]:
    """Validate and save a profile image file, returning (stored_filename, error)."""
    if file_storage is None or not getattr(file_storage, "filename", ""):
        return None, None

    safe_name = secure_filename(file_storage.filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_AVATAR_EXTENSIONS:
        return None, "Unsupported avatar image format. Use PNG, JPG, or WEBP."

    raw_bytes = file_storage.read()
    if not raw_bytes:
        return None, "Uploaded profile image is empty."
    if len(raw_bytes) > MAX_AVATAR_BYTES:
        return None, "Profile image exceeds 5 MB limit."
    if not _validate_avatar_magic_bytes(raw_bytes, ext):
        return None, "Uploaded image file contents do not match its extension."

    digest = hashlib.sha256(raw_bytes).hexdigest()[:12]
    stored_name = f"avatar_{digest}{ext}"
    user_dir = Path(upload_root) / str(user_id)
    user_dir.mkdir(parents=True, exist_ok=True)
    (user_dir / stored_name).write_bytes(raw_bytes)
    return stored_name, None


def register_user(
    *,
    email: str,
    password: str,
    role: str = "student",
    student_type: str = "independent",
    college_name: str | None = None,
    city_or_state: str | None = None,
    username: str | None = None,
    full_name: str | None = None,
    state: str | None = None,
    district: str | None = None,
    area: str | None = None,
    leaderboard_opt_in: bool = False,
) -> tuple[User | None, str | None]:
    """Create a new user and, for students, a full StudentProfile with username."""
    normalized_email = email.strip().lower()
    if role not in ROLE_CHOICES:
        return None, "Invalid account role selected."

    if User.query.filter_by(email=normalized_email).first() is not None:
        return None, "An account with this email already exists."

    cleaned_username = username.strip() if username and username.strip() else None
    if cleaned_username:
        if StudentProfile.query.filter_by(username=cleaned_username).first() is not None:
            return None, "That username is already taken."

    user = User(
        email=normalized_email,
        password_hash=hash_password(password),
        role=role,
    )
    db.session.add(user)
    db.session.flush()

    if role == "college_admin":
        college = _get_or_create_college(college_name)
        if college is not None:
            college.joined = True
            user.college_id = college.id

    if role == "student":
        account_type = student_type if student_type in ACCOUNT_TYPES else "independent"
        college = _get_or_create_college(college_name)
        resolved_username = cleaned_username or _generate_unique_username(normalized_email)
        clean_full_name = (full_name or "").strip()[:120] or None

        location_str, clean_state, clean_district, clean_area = _build_location_string(
            area=area,
            district=district,
            state=state,
            city_or_state=city_or_state,
        )
        # Preserve None if caller explicitly passed neither area nor city_or_state
        if not area and not city_or_state:
            location_str = None

        profile = StudentProfile(
            user_id=user.id,
            account_type=account_type,
            college_id=college.id if college else None,
            full_name=clean_full_name,
            state=clean_state,
            district=clean_district,
            area=clean_area,
            location=location_str,
            location_source="self_declared",
            leaderboard_opt_in=bool(leaderboard_opt_in),
            username=resolved_username,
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


def get_student_display_name(user_id: int, profile: StudentProfile | None = None, user: User | None = None) -> str:
    """Return the student's real display name (full name or username)."""
    if profile is None:
        profile = db.session.get(StudentProfile, user_id)
    if profile is not None:
        if profile.full_name and profile.full_name.strip():
            return profile.full_name.strip()
        if profile.username and profile.username.strip():
            return profile.username.strip()
    if user is None:
        user = db.session.get(User, user_id)
    if user is not None:
        return user.email.split("@", 1)[0]
    return f"Learner #{user_id}"


def get_student_onboarding_status(user: User) -> dict:
    """Build display-ready student profile, college link, and location data."""
    profile = user.student_profile
    if profile is None:
        return {
            "account_type": "independent",
            "full_name": user.email.split("@", 1)[0],
            "username": None,
            "bio": "",
            "avatar_filename": None,
            "github_username": "",
            "linkedin_url": "",
            "college_name": None,
            "college_joined": False,
            "college_verification_label": "Independent learner (no college linked)",
            "state": DEFAULT_STATE,
            "district": DEFAULT_DISTRICT,
            "area": "",
            "location": None,
            "location_source": "self_declared",
            "location_trust_note": "No location set",
            "leaderboard_opt_in": False,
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
        "full_name": profile.full_name or profile.username or user.email.split("@", 1)[0],
        "username": profile.username or "",
        "bio": profile.bio or "",
        "avatar_filename": profile.avatar_filename,
        "github_username": profile.github_username or "",
        "linkedin_url": profile.linkedin_url or "",
        "college_name": college_name,
        "college_joined": college_joined,
        "college_verification_label": college_label,
        "state": profile.state or DEFAULT_STATE,
        "district": profile.district or DEFAULT_DISTRICT,
        "area": profile.area or "",
        "location": profile.location,
        "location_source": profile.location_source,
        "location_trust_note": location_note,
        "leaderboard_opt_in": bool(profile.leaderboard_opt_in),
    }


def update_student_profile_settings(
    user: User,
    *,
    student_type: str,
    full_name: str | None = None,
    username: str | None = None,
    bio: str | None = None,
    college_name: str | None = None,
    state: str | None = None,
    district: str | None = None,
    area: str | None = None,
    city_or_state: str | None = None,
    github_username: str | None = None,
    linkedin_url: str | None = None,
    leaderboard_opt_in: bool | None = None,
    avatar_file=None,
    avatar_upload_root: Path | str | None = None,
) -> tuple[StudentProfile | None, str | None]:
    """Update all student profile settings, avatar photo, college link, and Pune area."""
    profile = user.student_profile
    if profile is None:
        profile = StudentProfile(user_id=user.id)
        db.session.add(profile)

    if username is not None and username.strip():
        clean_uname = username.strip()[:64]
        clash = StudentProfile.query.filter(
            StudentProfile.username == clean_uname,
            StudentProfile.user_id != user.id,
        ).first()
        if clash is not None:
            return None, "That username is already taken."
        profile.username = clean_uname
    elif not profile.username:
        profile.username = _generate_unique_username(user.email)

    if avatar_file is not None and getattr(avatar_file, "filename", ""):
        root = Path(avatar_upload_root) if avatar_upload_root else Path("instance") / "avatars"
        stored_avatar, err = save_profile_avatar(user.id, avatar_file, upload_root=root)
        if err:
            return None, err
        profile.avatar_filename = stored_avatar

    if full_name is not None:
        profile.full_name = full_name.strip()[:120] or profile.username
    if bio is not None:
        profile.bio = bio.strip()[:500] or None
    if github_username is not None:
        profile.github_username = github_username.strip()[:120] or None
    if linkedin_url is not None:
        clean_li = linkedin_url.strip()[:255]
        if clean_li and not clean_li.startswith(("http://", "https://")):
            return None, "LinkedIn URL must start with http:// or https://."
        profile.linkedin_url = clean_li or None

    profile.account_type = student_type if student_type in ACCOUNT_TYPES else "independent"
    college = _get_or_create_college(college_name)
    profile.college_id = college.id if college else None

    if area or city_or_state or state or district:
        loc_str, clean_state, clean_district, clean_area = _build_location_string(
            area=area,
            district=district,
            state=state,
            city_or_state=city_or_state,
        )
        profile.state = clean_state
        profile.district = clean_district
        profile.area = clean_area
        if area or city_or_state:
            profile.location = loc_str
        profile.location_source = "self_declared"

    if leaderboard_opt_in is not None:
        profile.leaderboard_opt_in = bool(leaderboard_opt_in)

    db.session.commit()
    return profile, None


def update_student_onboarding(
    user: User,
    *,
    student_type: str,
    college_name: str | None = None,
    city_or_state: str | None = None,
) -> StudentProfile:
    """Backward-compatible wrapper for profile settings updates."""
    profile, _err = update_student_profile_settings(
        user,
        student_type=student_type,
        college_name=college_name,
        city_or_state=city_or_state,
    )
    assert profile is not None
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
