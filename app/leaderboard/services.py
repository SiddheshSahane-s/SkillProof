"""Business logic for the leaderboard module.

Redis sorted-set rankings (with in-memory fallback for local SQLite dev),
verified-skills-only aggregation, opt-in privacy, optional username,
location granularity rules, and minimum group size threshold.
"""

import re

from flask import current_app, has_app_context
from sqlalchemy import func

from app.auth.models import StudentProfile
from app.extensions import db
from app.scoring.models import PointsLedger
from app.skills.models import Skill, UserSkill

VALID_SCOPES = ("area", "city", "district", "state", "country", "global")
DEFAULT_MIN_GROUP_SIZE = 3

# In-memory sorted-set fallback: {key: {member_str: score}}
_IN_MEMORY_ZSETS: dict[str, dict[str, float]] = {}


def _slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_") or "unknown"


def _get_redis_client():
    redis_url = ""
    if has_app_context():
        redis_url = current_app.config.get("REDIS_URL", "") or ""
    if not redis_url or not redis_url.startswith("redis://"):
        return None
    try:
        import redis

        client = redis.Redis.from_url(redis_url, decode_responses=True)
        client.ping()
        return client
    except Exception:
        return None


def _zset_clear_prefix(prefix: str) -> None:
    client = _get_redis_client()
    if client is not None:
        keys = list(client.scan_iter(match=f"{prefix}*"))
        if keys:
            client.delete(*keys)
        return

    for key in [k for k in _IN_MEMORY_ZSETS if k.startswith(prefix)]:
        del _IN_MEMORY_ZSETS[key]


def _zset_add(key: str, member: str, score: float) -> None:
    client = _get_redis_client()
    if client is not None:
        client.zadd(key, {member: float(score)})
        return

    bucket = _IN_MEMORY_ZSETS.setdefault(key, {})
    bucket[member] = float(score)


def _zset_card(key: str) -> int:
    client = _get_redis_client()
    if client is not None:
        return int(client.zcard(key))
    return len(_IN_MEMORY_ZSETS.get(key, {}))


def _zset_revrange(key: str, limit: int = 50) -> list[tuple[str, float]]:
    client = _get_redis_client()
    if client is not None:
        return [
            (str(m), float(s))
            for m, s in client.zrevrange(key, 0, max(0, limit - 1), withscores=True)
        ]
    bucket = _IN_MEMORY_ZSETS.get(key, {})
    return sorted(bucket.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]


def _location_keys_for_profile(profile: StudentProfile) -> dict[str, str]:
    """Derive scope -> location_key respecting independent learner city/state rule."""
    keys: dict[str, str] = {"global": "global"}
    raw = (profile.location or "").strip()
    if not raw:
        return keys

    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) >= 1:
        keys["city"] = _slugify(parts[0])
    if len(parts) >= 2:
        keys["state"] = _slugify(parts[1])
    if len(parts) >= 3:
        keys["country"] = _slugify(parts[2])

    # Independent / self-declared locations are restricted to city/state level only.
    if profile.location_source == "verified":
        if len(parts) >= 1:
            keys["area"] = _slugify(parts[0])
            keys["district"] = _slugify(parts[0])
    return keys


def make_leaderboard_key(
    scope: str,
    *,
    skill_id: int | None = None,
    domain: str | None = None,
    location_key: str = "global",
) -> str:
    """Build Redis sorted set key: lb:{scope}:{skill|domain|overall}:{location_key}."""
    safe_scope = scope if scope in VALID_SCOPES else "global"
    safe_loc = _slugify(location_key) if safe_scope != "global" else "global"
    if skill_id is not None:
        subject = f"skill_{skill_id}"
    elif domain:
        subject = f"domain_{_slugify(domain)}"
    else:
        subject = "overall"
    return f"lb:{safe_scope}:{subject}:{safe_loc}"


def rebuild_leaderboards() -> int:
    """Rebuild all lb:* sorted sets from opted-in students' verified skill points."""
    _zset_clear_prefix("lb:")

    opted_in_profiles = StudentProfile.query.filter_by(leaderboard_opt_in=True).all()
    if not opted_in_profiles:
        return 0

    skills_by_id = {s.id: s for s in Skill.query.all()}
    updated_users = 0

    for profile in opted_in_profiles:
        user_id = profile.user_id
        verified_skill_ids = {
            row.skill_id
            for row in UserSkill.query.filter(
                UserSkill.user_id == user_id,
                UserSkill.status != "unverified",
            ).all()
        }
        if not verified_skill_ids:
            continue

        skill_points_rows = (
            db.session.query(
                PointsLedger.skill_id,
                func.coalesce(func.sum(PointsLedger.points), 0.0),
            )
            .filter(
                PointsLedger.user_id == user_id,
                PointsLedger.skill_id.in_(verified_skill_ids),
            )
            .group_by(PointsLedger.skill_id)
            .all()
        )
        if not skill_points_rows:
            continue

        overall_total = 0.0
        domain_totals: dict[str, float] = {}
        skill_totals: dict[int, float] = {}

        for skill_id, pts in skill_points_rows:
            pts_val = round(float(pts or 0.0), 2)
            if pts_val <= 0.0:
                continue
            overall_total += pts_val
            skill_totals[skill_id] = pts_val
            skill_obj = skills_by_id.get(skill_id)
            if skill_obj:
                domain_totals[skill_obj.domain] = (
                    domain_totals.get(skill_obj.domain, 0.0) + pts_val
                )

        if overall_total <= 0.0:
            continue

        member = str(user_id)
        loc_map = _location_keys_for_profile(profile)

        for scope, loc_key in loc_map.items():
            _zset_add(
                make_leaderboard_key(scope, location_key=loc_key),
                member,
                round(overall_total, 2),
            )
            for skill_id, pts_val in skill_totals.items():
                _zset_add(
                    make_leaderboard_key(scope, skill_id=skill_id, location_key=loc_key),
                    member,
                    round(pts_val, 2),
                )
            for domain_name, dom_pts in domain_totals.items():
                _zset_add(
                    make_leaderboard_key(
                        scope, domain=domain_name, location_key=loc_key
                    ),
                    member,
                    round(dom_pts, 2),
                )

        updated_users += 1

    return updated_users


def sync_user_leaderboard(_user_id: int | None = None) -> int:
    """Refresh sorted-set leaderboards after points or preference changes."""
    return rebuild_leaderboards()


def _resolve_skill_id(skill_param: str | int | None) -> int | None:
    if skill_param is None or str(skill_param).strip() == "":
        return None
    raw = str(skill_param).strip()
    if raw.isdigit():
        return int(raw)
    skill = Skill.query.filter(func.lower(Skill.name) == raw.lower()).first()
    return skill.id if skill else -1


def query_leaderboard(
    *,
    scope: str = "global",
    skill: str | int | None = None,
    domain: str | None = None,
    location_key: str = "global",
    min_group_size: int | None = None,
    viewer_user_id: int | None = None,
    limit: int = 50,
) -> dict:
    """Query ranked leaderboard entries, hiding groups below minimum group size."""
    safe_scope = scope if scope in VALID_SCOPES else "global"
    threshold = (
        int(min_group_size)
        if min_group_size is not None
        else int(
            current_app.config.get("LEADERBOARD_MIN_GROUP_SIZE", DEFAULT_MIN_GROUP_SIZE)
            if has_app_context()
            else DEFAULT_MIN_GROUP_SIZE
        )
    )

    resolved_skill_id = _resolve_skill_id(skill)
    if resolved_skill_id == -1:
        return {
            "scope": safe_scope,
            "location_key": location_key,
            "visible": False,
            "group_size": 0,
            "min_group_size": threshold,
            "reason": f"Unknown skill '{skill}'.",
            "entries": [],
        }

    key = make_leaderboard_key(
        safe_scope,
        skill_id=resolved_skill_id,
        domain=domain.strip() if domain else None,
        location_key=location_key or "global",
    )

    group_size = _zset_card(key)
    if group_size < threshold:
        return {
            "key": key,
            "scope": safe_scope,
            "location_key": "global" if safe_scope == "global" else _slugify(location_key or "global"),
            "visible": False,
            "group_size": group_size,
            "min_group_size": threshold,
            "reason": (
                f"Leaderboard hidden below minimum group size ({group_size}/{threshold})."
            ),
            "entries": [],
        }

    raw_entries = _zset_revrange(key, limit=limit)
    user_ids = [int(member) for member, _score in raw_entries]
    profiles = (
        {
            p.user_id: p
            for p in StudentProfile.query.filter(StudentProfile.user_id.in_(user_ids)).all()
        }
        if user_ids
        else {}
    )

    entries = []
    for idx, (member, score) in enumerate(raw_entries, start=1):
        uid = int(member)
        prof = profiles.get(uid)
        display_name = (prof.username if prof and prof.username else f"Learner #{uid}")
        entries.append(
            {
                "rank": idx,
                "user_id": uid,
                "display_name": display_name,
                "points": round(float(score), 2),
                "is_me": viewer_user_id is not None and uid == viewer_user_id,
            }
        )

    return {
        "key": key,
        "scope": safe_scope,
        "location_key": "global" if safe_scope == "global" else _slugify(location_key or "global"),
        "visible": True,
        "group_size": group_size,
        "min_group_size": threshold,
        "entries": entries,
    }


def update_leaderboard_preferences(
    user_id: int,
    *,
    opt_in: bool,
    username: str | None = None,
) -> tuple[StudentProfile | None, str | None]:
    """Update student's leaderboard opt-in flag and optional username handle."""
    profile = db.session.get(StudentProfile, user_id)
    if profile is None:
        profile = StudentProfile(user_id=user_id, account_type="independent")
        db.session.add(profile)

    cleaned_username = username.strip() if username and username.strip() else None
    if cleaned_username:
        if len(cleaned_username) < 3:
            return None, "Public username must be at least 3 characters."
        existing = StudentProfile.query.filter(
            StudentProfile.username == cleaned_username,
            StudentProfile.user_id != user_id,
        ).first()
        if existing is not None:
            return None, "That public username is already taken."

    profile.leaderboard_opt_in = bool(opt_in)
    profile.username = cleaned_username
    db.session.commit()
    rebuild_leaderboards()
    return profile, None
