"""Step 9 tests for skill-gap engine formulas, topological order, and AI assistant."""

import unittest

from app import create_app
from app.auth.services import register_user
from app.config import TestingConfig
from app.extensions import db
from app.gap_engine.models import Job, JobSkill
from app.gap_engine.services import compute_role_gap_report, topological_order_gaps
from app.skills.models import Skill, SkillPrerequisite, UserSkill
from app.skills.services import seed_skill_ontology


class GapEngineAndAssistantTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        seed_skill_ontology()

        self.student, _ = register_user(
            email="gap_student@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
        )
        self.python = Skill.query.filter_by(name="Python").one()
        self.stats = Skill.query.filter_by(name="Statistics").one()
        self.ml = Skill.query.filter_by(name="Machine Learning").one()

        # Create 2 synthetic ML Engineer jobs with known exact demand:
        # Python: 2/2 = 1.0, Statistics: 1/2 = 0.5, Machine Learning: 2/2 = 1.0
        j1 = Job(title="ML Test Role", domain="AI/ML", raw_text="Python, Statistics, ML")
        j2 = Job(title="ML Test Role", domain="AI/ML", raw_text="Python, ML")
        db.session.add_all([j1, j2])
        db.session.flush()
        db.session.add_all(
            [
                JobSkill(job_id=j1.id, skill_id=self.python.id, confidence=1.0),
                JobSkill(job_id=j1.id, skill_id=self.stats.id, confidence=1.0),
                JobSkill(job_id=j1.id, skill_id=self.ml.id, confidence=1.0),
                JobSkill(job_id=j2.id, skill_id=self.python.id, confidence=1.0),
                JobSkill(job_id=j2.id, skill_id=self.ml.id, confidence=1.0),
            ]
        )
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _login_student(self):
        self.client.post(
            "/login",
            data={
                "email": "gap_student@example.com",
                "password": "StrongPassword123",
            },
        )

    def test_gap_formula_verified_skills_only_and_topological_order(self):
        # Unverified skills count as level 0.0 -> role_fit = 0.0%
        db.session.add(
            UserSkill(user_id=self.student.id, skill_id=self.python.id, status="unverified")
        )
        db.session.commit()

        report_unverified = compute_role_gap_report(self.student.id, "ML Test Role")
        self.assertEqual(report_unverified["role_fit_pct"], 0.0)
        self.assertEqual(report_unverified["verified_skills_used"], 0)
        self.assertEqual(len(report_unverified["gaps"]), 3)
        for g in report_unverified["gaps"]:
            self.assertIn("reason", g)
            self.assertIn("evidence", g)
            self.assertIsNotNone(g["suggested_project"])

        # Topological learning order must place Python and Statistics BEFORE Machine Learning
        order_names = [s["skill_name"] for s in report_unverified["learning_order"]]
        self.assertLess(order_names.index("Python"), order_names.index("Machine Learning"))
        self.assertLess(order_names.index("Statistics"), order_names.index("Machine Learning"))

        # Verify Python as fully_verified (level 1.0):
        # sum_demand = 1.0 + 0.5 + 1.0 = 2.5
        # sum_gap    = 0.0 + 0.5 + 1.0 = 1.5
        # role_fit   = 1 - 1.5/2.5 = 0.4 -> 40.0%
        us_py = db.session.get(UserSkill, (self.student.id, self.python.id))
        us_py.status = "fully_verified"
        db.session.commit()

        report_verified = compute_role_gap_report(self.student.id, "ML Test Role")
        self.assertEqual(report_verified["role_fit"], 0.4)
        self.assertEqual(report_verified["role_fit_pct"], 40.0)
        self.assertEqual(report_verified["gaps"][0]["skill_name"], "Machine Learning")

    def test_topological_sort_breaks_ties_by_gap_desc(self):
        prereqs = {
            row.skill_id: []
            for row in SkillPrerequisite.query.all()
        }
        for row in SkillPrerequisite.query.all():
            prereqs.setdefault(row.skill_id, []).append(row.prerequisite_id)

        items = [
            {"skill_id": self.ml.id, "skill_name": "Machine Learning", "gap": 1.0},
            {"skill_id": self.stats.id, "skill_name": "Statistics", "gap": 0.5},
            {"skill_id": self.python.id, "skill_name": "Python", "gap": 0.8},
        ]
        ordered = topological_order_gaps(items, prereqs)
        self.assertEqual(
            [it["skill_name"] for it in ordered],
            ["Python", "Statistics", "Machine Learning"],
        )

    def test_gap_endpoints_and_assistant_explain_computed_json_only(self):
        self._login_student()
        db.session.add(
            UserSkill(user_id=self.student.id, skill_id=self.python.id, status="tested")
        )
        db.session.commit()

        gap_resp = self.client.get("/api/me/gap?role=ML%20Test%20Role")
        self.assertEqual(gap_resp.status_code, 200)
        gap_data = gap_resp.get_json()
        # Python tested=0.4 -> gap=0.6; sum_gap=0.6+0.5+1.0=2.1; role_fit=1-(2.1/2.5)=0.16 (16.0%)
        self.assertEqual(gap_data["role_fit_pct"], 16.0)

        page_resp = self.client.get("/student/gaps?role=ML%20Test%20Role")
        self.assertEqual(page_resp.status_code, 200)
        self.assertIn(b"16.0% Ready", page_resp.data)
        self.assertIn(b"assistant-chat-form", page_resp.data)
        self.assertIn(b"gapComparisonChart", page_resp.data)

        explain_resp = self.client.post(
            "/api/assistant/explain",
            json={"role": "ML Test Role", "question": "What should I build next?"},
        )
        self.assertEqual(explain_resp.status_code, 200)
        exp = explain_resp.get_json()
        self.assertEqual(exp["role_fit_pct"], 16.0)
        self.assertIn("16.0%", exp["explanation"])
        self.assertIn("Machine Learning", exp["explanation"])
        self.assertEqual(len(exp["top_actions"]), 3)


if __name__ == "__main__":
    unittest.main()
