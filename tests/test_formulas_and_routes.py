"""Step 13 tests for deterministic formulas, route contracts, and evaluation metrics."""

import unittest

from app import create_app
from app.auth.models import College
from app.auth.services import register_user
from app.config import TestingConfig
from app.evidence.services import analyze_github_commits
from app.extensions import db
from app.gap_engine.services import (
    compute_role_gap_report,
    compute_skill_demand,
    run_jd_pipeline,
)
from app.integrity.services import winnow_fingerprints
from app.passport.services import create_passport
from app.recruiter.services import rank_candidates_for_requirement
from app.scoring.services import compute_evidence_points
from app.skills.models import Skill, UserSkill
from app.skills.services import seed_skill_ontology
from scripts.evaluate_all import run_all_evaluations


class FormulasRoutesAndEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        seed_skill_ontology()
        run_jd_pipeline(use_llm=False)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_all_formulas_same_input_same_output(self):
        # 1. Scoring formula
        p1 = compute_evidence_points(
            category="project", accepted=True, difficulty="hard", age_in_days=45.0
        )
        p2 = compute_evidence_points(
            category="project", accepted=True, difficulty="hard", age_in_days=45.0
        )
        self.assertEqual(p1, p2)

        # 2. Demand formula
        d1 = compute_skill_demand("Data Analyst")
        d2 = compute_skill_demand("Data Analyst")
        self.assertEqual(d1, d2)

        # 3. Winnowing fingerprints
        code = "def add_numbers(a, b):\n    return a + b\n"
        self.assertEqual(winnow_fingerprints(code), winnow_fingerprints(code))

        # 4. Commit analyzer
        commits = [
            {"sha": "1", "author_login": "dev", "timestamp": "2026-10-01T10:00:00Z", "changes": 20},
            {"sha": "2", "author_login": "dev", "timestamp": "2026-10-03T10:00:00Z", "changes": 25},
            {"sha": "3", "author_login": "dev", "timestamp": "2026-10-05T10:00:00Z", "changes": 15},
        ]
        self.assertEqual(
            analyze_github_commits(commits, expected_owner="dev"),
            analyze_github_commits(commits, expected_owner="dev"),
        )

        # 5. Gap report & recruiter matching
        student, _ = register_user(
            email="det_student@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
        )
        py = Skill.query.filter_by(name="Python").one()
        db.session.add(UserSkill(user_id=student.id, skill_id=py.id, status="tested"))
        db.session.commit()

        g1 = compute_role_gap_report(student.id, "Data Analyst")
        g2 = compute_role_gap_report(student.id, "Data Analyst")
        self.assertEqual(g1, g2)

        r1 = rank_candidates_for_requirement("Python and SQL")
        r2 = rank_candidates_for_requirement("Python and SQL")
        self.assertEqual(r1, r2)

    def test_all_core_pages_and_api_routes_respond_cleanly(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/login").status_code, 200)
        self.assertEqual(self.client.get("/signup").status_code, 200)

        student, _ = register_user(
            email="route_student@example.com",
            password="StrongPassword123",
            role="student",
            student_type="college",
            college_name="Route College",
        )
        recruiter, _ = register_user(
            email="route_recruiter@example.com",
            password="StrongPassword123",
            role="recruiter",
        )
        _admin, _ = register_user(
            email="route_admin@example.com",
            password="StrongPassword123",
            role="college_admin",
        )
        college = College.query.filter_by(name="Route College").one()
        py = Skill.query.filter_by(name="Python").one()
        passport, _ = create_passport(student.id, job_ref="Data Analyst")

        # Student routes
        self.client.post(
            "/login",
            data={"email": "route_student@example.com", "password": "StrongPassword123"},
        )
        for path in (
            "/student/dashboard",
            "/student/onboarding",
            "/student/skills",
            f"/student/test/{py.id}",
            "/student/evidence",
            "/student/integrity",
            "/student/leaderboard",
            "/student/gaps",
            "/student/passport",
            "/api/me/points",
            "/api/me/flags",
            "/api/me/gap?role=Data%20Analyst",
            f"/verify/{passport.token}",
        ):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f"Unexpected status on {path}")
        self.client.post("/logout")

        # Recruiter route
        self.client.post(
            "/login",
            data={"email": "route_recruiter@example.com", "password": "StrongPassword123"},
        )
        self.assertEqual(self.client.get("/recruiter/search").status_code, 200)
        self.client.post("/logout")

        # College admin route
        self.client.post(
            "/login",
            data={"email": "route_admin@example.com", "password": "StrongPassword123"},
        )
        self.assertEqual(
            self.client.get(f"/college/dashboard?college_id={college.id}").status_code,
            200,
        )

    def test_evaluation_metrics_meet_quality_thresholds(self):
        metrics = run_all_evaluations()
        self.assertGreaterEqual(metrics["skill_extraction"]["precision"], 0.85)
        self.assertGreaterEqual(metrics["skill_extraction"]["recall"], 0.85)
        self.assertGreaterEqual(metrics["ontology_matching"]["accuracy"], 0.85)
        self.assertGreaterEqual(metrics["integrity_flags"]["flag_precision"], 0.85)
        self.assertGreaterEqual(metrics["integrity_flags"]["flag_recall"], 0.85)
        self.assertGreater(metrics["role_fit_improvement"]["improvement_pct"], 0.0)
        self.assertTrue(metrics["recruiter_ranking_agreement"]["top_1_matches_human_pick"])
        self.assertEqual(metrics["recruiter_ranking_agreement"]["pairwise_agreement"], 1.0)


if __name__ == "__main__":
    unittest.main()
