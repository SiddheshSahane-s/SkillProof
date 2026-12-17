"""Business logic for the scoring module.

Deterministic points formula, single-award repo deduplication, per-category
caps, recency decay, and append-only points_ledger persistence.
"""

from datetime import datetime, timezone

from sqlalchemy import func

from app.evidence.models import Evidence
from app.extensions import db
from app.scoring.models import PointsLedger
from app.skills.models import UserSkill

BASE_POINTS_BY_CATEGORY = {
    "assessment": 100.0,
    "github": 150.0,
    "project": 120.0,
    "certificate": 80.0,
}

DIFFICULTY_MULTIPLIERS = {
    "easy": 1.0,
    "medium": 1.5,
    "hard": 2.0,
}

CATEGORY_CAPS = {
    "assessment": 300.0,
    "github": 450.0,
    "project": 360.0,
    "certificate": 240.0,
}

DEFAULT_HALF_LIFE_DAYS = 180.0


def compute_evidence_points(
    *,
    category: str,
    accepted: bool,
    difficulty: str = "medium",
    age_in_days: float = 0.0,
    half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
) -> dict:
    """Compute points = base * difficulty * integrity_factor * recency_decay."""
    base = BASE_POINTS_BY_CATEGORY.get(category, 100.0)
    difficulty_key = difficulty if difficulty in DIFFICULTY_MULTIPLIERS else "medium"
    difficulty_mult = DIFFICULTY_MULTIPLIERS[difficulty_key]
    integrity_factor = 1.0 if accepted else 0.0

    safe_age = max(0.0, float(age_in_days))
    safe_half_life = max(1.0, float(half_life_days))
    recency_decay = 0.5 ** (safe_age / safe_half_life)

    raw_points = base * difficulty_mult * integrity_factor * recency_decay
    return {
        "points": round(raw_points, 4),
        "factors": {
            "category": category,
            "base": base,
            "difficulty": difficulty_key,
            "difficulty_multiplier": difficulty_mult,
            "integrity_factor": integrity_factor,
            "age_in_days": round(safe_age, 4),
            "half_life_days": safe_half_life,
            "recency_decay": round(recency_decay, 6),
        },
    }


def _extract_repo_key(evidence: Evidence) -> str | None:
    if evidence.type != "github":
        return None
    payload = evidence.payload or {}
    raw = payload.get("repo_full_name") or payload.get("repo_url")
    if not raw:
        return None
    cleaned = str(raw).strip().lower()
    if cleaned.startswith("https://github.com/"):
        cleaned = cleaned[len("https://github.com/") :]
    return cleaned.strip("/")


def _repo_already_awarded(user_id: int, repo_key: str) -> bool:
    existing_rows = (
        db.session.query(PointsLedger, Evidence)
        .join(Evidence, Evidence.id == PointsLedger.evidence_id)
        .filter(
            PointsLedger.user_id == user_id,
            PointsLedger.points > 0,
            Evidence.type == "github",
        )
        .all()
    )
    for _ledger, ev in existing_rows:
        if _extract_repo_key(ev) == repo_key:
            return True
    return False


def _get_category_points_total(user_id: int, category: str) -> float:
    total = (
        db.session.query(func.coalesce(func.sum(PointsLedger.points), 0.0))
        .join(Evidence, Evidence.id == PointsLedger.evidence_id)
        .filter(PointsLedger.user_id == user_id, Evidence.type == category)
        .scalar()
    )
    return float(total or 0.0)


def award_points_for_evidence(
    evidence_id: int,
    *,
    difficulty: str = "medium",
    age_in_days: float | None = None,
    half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
    now: datetime | None = None,
) -> dict:
    """Compute and append points to points_ledger enforcing caps and single repo award."""
    evidence = db.session.get(Evidence, evidence_id)
    if evidence is None:
        raise ValueError("Evidence record not found.")

    if not evidence.accepted:
        calc = compute_evidence_points(
            category=evidence.type,
            accepted=False,
            difficulty=difficulty,
            age_in_days=0.0 if age_in_days is None else age_in_days,
            half_life_days=half_life_days,
        )
        return {
            "awarded": False,
            "points": 0.0,
            "reason": "Evidence not accepted (integrity_factor = 0).",
            "factors": calc["factors"],
        }

    # Same evidence record earns points at most once.
    already = PointsLedger.query.filter(
        PointsLedger.evidence_id == evidence.id,
        PointsLedger.points > 0,
    ).first()
    if already is not None:
        return {
            "awarded": False,
            "points": 0.0,
            "reason": "Points already awarded for this evidence.",
            "ledger_id": already.id,
        }

    # Same GitHub repo earns points once per student.
    repo_key = _extract_repo_key(evidence)
    if repo_key and _repo_already_awarded(evidence.user_id, repo_key):
        return {
            "awarded": False,
            "points": 0.0,
            "reason": f"Repository '{repo_key}' has already earned points once.",
        }

    if age_in_days is None:
        ref_now = now or datetime.now(timezone.utc)
        created = evidence.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        computed_age = max(0.0, (ref_now - created).total_seconds() / 86400.0)
    else:
        computed_age = max(0.0, float(age_in_days))

    calc = compute_evidence_points(
        category=evidence.type,
        accepted=True,
        difficulty=difficulty,
        age_in_days=computed_age,
        half_life_days=half_life_days,
    )

    cap = CATEGORY_CAPS.get(evidence.type, 300.0)
    prior_category_total = _get_category_points_total(evidence.user_id, evidence.type)
    remaining_cap = max(0.0, cap - prior_category_total)
    final_points = round(min(calc["points"], remaining_cap), 2)

    factors = dict(calc["factors"])
    factors["category_cap"] = cap
    factors["category_total_before"] = round(prior_category_total, 2)
    factors["capped"] = final_points < round(calc["points"], 2)
    if repo_key:
        factors["repo_key"] = repo_key

    if final_points <= 0.0:
        return {
            "awarded": False,
            "points": 0.0,
            "reason": f"Per-category cap ({cap}) reached for {evidence.type}.",
            "factors": factors,
        }

    entry = PointsLedger(
        user_id=evidence.user_id,
        skill_id=evidence.skill_id,
        evidence_id=evidence.id,
        points=final_points,
        factors=factors,
    )
    db.session.add(entry)
    db.session.commit()

    from app.leaderboard.services import sync_user_leaderboard

    sync_user_leaderboard(evidence.user_id)

    return {
        "awarded": True,
        "ledger_id": entry.id,
        "points": final_points,
        "factors": factors,
    }


def get_user_points_summary(user_id: int) -> dict:
    """Return total verified points, per-skill breakdown, category caps, and ledger rows."""
    verified_skill_ids = {
        row.skill_id
        for row in UserSkill.query.filter(
            UserSkill.user_id == user_id,
            UserSkill.status != "unverified",
        ).all()
    }

    rows = (
        db.session.query(PointsLedger, Evidence)
        .outerjoin(Evidence, Evidence.id == PointsLedger.evidence_id)
        .filter(PointsLedger.user_id == user_id)
        .order_by(PointsLedger.created_at.desc(), PointsLedger.id.desc())
        .all()
    )

    total_ledger_points = 0.0
    verified_points = 0.0
    by_skill: dict[int, float] = {}
    by_category: dict[str, float] = {cat: 0.0 for cat in CATEGORY_CAPS}
    ledger_items = []

    for ledger, ev in rows:
        pts = float(ledger.points)
        total_ledger_points += pts
        if ledger.skill_id in verified_skill_ids:
            verified_points += pts
            by_skill[ledger.skill_id] = round(
                by_skill.get(ledger.skill_id, 0.0) + pts, 2
            )
        cat = (ev.type if ev else None) or (ledger.factors or {}).get("category")
        if cat in by_category:
            by_category[cat] = round(by_category[cat] + pts, 2)

        ledger_items.append(
            {
                "id": ledger.id,
                "skill_id": ledger.skill_id,
                "evidence_id": ledger.evidence_id,
                "category": cat,
                "points": round(pts, 2),
                "factors": ledger.factors,
                "created_at": ledger.created_at.isoformat() if ledger.created_at else None,
            }
        )

    return {
        "user_id": user_id,
        "verified_points": round(verified_points, 2),
        "total_ledger_points": round(total_ledger_points, 2),
        "by_skill": by_skill,
        "by_category": by_category,
        "category_caps": CATEGORY_CAPS,
        "ledger": ledger_items,
    }
