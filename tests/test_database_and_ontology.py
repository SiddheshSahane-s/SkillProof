"""Step 2 tests for the 14 database tables and skill ontology seeding."""

import pytest
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.auth.models import College, StudentProfile, User
from app.config import TestingConfig
from app.extensions import db
from app.skills.models import Skill, SkillAlias, SkillPrerequisite, UserSkill
from app.skills.services import seed_skill_ontology

EXPECTED_TABLES = {
    "users",
    "colleges",
    "student_profiles",
    "skills",
    "skill_aliases",
    "skill_prerequisites",
    "user_skills",
    "evidence",
    "integrity_flags",
    "points_ledger",
    "jobs",
    "job_skills",
    "passports",
    "contact_requests",
}


@pytest.fixture()
def app():
    application = create_app(TestingConfig)
    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


def test_all_expected_tables_exist(app):
    assert EXPECTED_TABLES.issubset(set(db.metadata.tables.keys()))


def test_seed_ontology_is_idempotent_and_valid(app):
    first = seed_skill_ontology()
    assert 40 <= first["total_skills"] <= 60
    assert first["skills_created"] == first["total_skills"]

    second = seed_skill_ontology()
    assert second["skills_created"] == 0
    assert second["aliases_created"] == 0
    assert second["prerequisites_created"] == 0
    assert second["total_skills"] == first["total_skills"]

    skills_by_name = {s.name: s for s in Skill.query.all()}
    docker = skills_by_name["Docker"]
    linux = skills_by_name["Linux"]
    ml = skills_by_name["Machine Learning"]
    python = skills_by_name["Python"]
    stats = skills_by_name["Statistics"]

    prereq_pairs = {
        (row.skill_id, row.prerequisite_id) for row in SkillPrerequisite.query.all()
    }
    assert (docker.id, linux.id) in prereq_pairs
    assert (ml.id, python.id) in prereq_pairs
    assert (ml.id, stats.id) in prereq_pairs
    assert SkillAlias.query.filter_by(skill_id=ml.id, alias="ml").first() is not None


def test_user_skill_status_constraint_and_independent_profile(app):
    seed_skill_ontology()
    python_skill = Skill.query.filter_by(name="Python").one()

    user = User(email="learner@example.com", password_hash="hashed", role="student")
    db.session.add(user)
    db.session.flush()

    profile = StudentProfile(
        user_id=user.id,
        account_type="independent",
        college_id=None,
        location="Pune",
        location_source="self_declared",
    )
    db.session.add(profile)
    db.session.add(UserSkill(user_id=user.id, skill_id=python_skill.id, status="tested"))
    db.session.commit()

    saved_profile = db.session.get(StudentProfile, user.id)
    assert saved_profile.college_id is None
    assert saved_profile.account_type == "independent"

    bad_skill = Skill.query.filter_by(name="SQL").one()
    db.session.add(UserSkill(user_id=user.id, skill_id=bad_skill.id, status="invalid_state"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
