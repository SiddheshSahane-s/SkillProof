"""Step 1 smoke tests for SkillProof application factory and core endpoints."""

from app import create_app
from app.config import TestingConfig

EXPECTED_BLUEPRINTS = {
    "auth",
    "skills",
    "evidence",
    "integrity",
    "scoring",
    "gap_engine",
    "assistant",
    "leaderboard",
    "passport",
    "recruiter",
    "analytics",
}


def test_blueprints_registered():
    app = create_app(TestingConfig)
    assert EXPECTED_BLUEPRINTS.issubset(set(app.blueprints.keys()))


def test_home_page():
    app = create_app(TestingConfig)
    client = app.test_client()
    response = client.get("/")
    assert response.status_code == 200
    assert b"SkillProof" in response.data


def test_health_endpoint():
    app = create_app(TestingConfig)
    client = app.test_client()
    response = client.get("/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}
