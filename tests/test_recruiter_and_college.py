"""Step 11 tests for recruiter verified matching, contact consent, and college analytics."""

import unittest

from app import create_app
from app.auth.models import College
from app.auth.services import register_user
from app.config import TestingConfig
from app.extensions import db
from app.skills.models import Skill, UserSkill
from app.skills.services import seed_skill_ontology


class RecruiterAndCollegeTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        seed_skill_ontology()

        self.python = Skill.query.filter_by(name="Python").one()
        self.sql = Skill.query.filter_by(name="SQL").one()
        self.flask = Skill.query.filter_by(name="Flask").one()

        self.recruiter, _ = register_user(
            email="recruiter_one@example.com",
            password="StrongPassword123",
            role="recruiter",
        )
        self.college_admin, _ = register_user(
            email="dean@college.edu",
            password="StrongPassword123",
            role="college_admin",
        )

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _login(self, email: str):
        self.client.post(
            "/login",
            data={"email": email, "password": "StrongPassword123"},
        )

    def test_recruiter_verified_matching_and_consent_gated_contact(self):
        s_unverified, _ = register_user(
            email="unverified_s@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
        )
        s_tested, _ = register_user(
            email="tested_s@example.com",
            password="StrongPassword123",
            role="student",
            student_type="college",
            college_name="Secret College Name",
        )
        s_full, _ = register_user(
            email="full_s@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
        )

        db.session.add_all(
            [
                UserSkill(user_id=s_unverified.id, skill_id=self.python.id, status="unverified"),
                UserSkill(user_id=s_tested.id, skill_id=self.python.id, status="tested"),
                UserSkill(user_id=s_full.id, skill_id=self.python.id, status="fully_verified"),
                UserSkill(user_id=s_full.id, skill_id=self.sql.id, status="fully_verified"),
            ]
        )
        db.session.commit()

        self._login("recruiter_one@example.com")
        search_resp = self.client.post(
            "/api/recruiter/search",
            json={"requirement_text": "Need Python and SQL engineer"},
        )
        self.assertEqual(search_resp.status_code, 200)
        data = search_resp.get_json()

        self.assertEqual(data["total_matches"], 2)
        cands = data["candidates"]
        self.assertEqual(cands[0]["student_id"], s_full.id)
        self.assertEqual(cands[0]["match_score_pct"], 100.0)
        self.assertEqual(cands[1]["student_id"], s_tested.id)
        self.assertIsNone(cands[0]["contact_details"])
        self.assertNotIn(b"full_s@example.com", search_resp.data)
        self.assertNotIn(b"Secret College Name", search_resp.data)

        # Recruiter sends contact request
        req_resp = self.client.post(
            "/api/recruiter/contact",
            json={"student_id": s_full.id},
        )
        self.assertEqual(req_resp.status_code, 201)
        request_id = req_resp.get_json()["request_id"]

        # While pending, contact details stay hidden
        search_pending = self.client.post(
            "/api/recruiter/search",
            json={"requirement_text": "Python and SQL"},
        ).get_json()
        self.assertEqual(search_pending["candidates"][0]["contact_status"], "pending")
        self.assertIsNone(search_pending["candidates"][0]["contact_details"])
        self.client.post("/logout")

        # Student accepts request
        self._login("full_s@example.com")
        accept_resp = self.client.post(
            f"/api/me/contact-requests/{request_id}/respond",
            json={"decision": "accepted"},
        )
        self.assertEqual(accept_resp.status_code, 200)
        self.assertEqual(accept_resp.get_json()["status"], "accepted")
        self.client.post("/logout")

        # Now recruiter sees contact details
        self._login("recruiter_one@example.com")
        search_accepted = self.client.post(
            "/api/recruiter/search",
            json={"requirement_text": "Python and SQL"},
        ).get_json()
        self.assertEqual(search_accepted["candidates"][0]["contact_status"], "accepted")
        self.assertEqual(
            search_accepted["candidates"][0]["contact_details"]["email"],
            "full_s@example.com",
        )

    def test_college_aggregate_analytics_threshold_and_linked_students_only(self):
        # Independent student (must NOT count in college cohort)
        indie, _ = register_user(
            email="indie_only@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
        )
        db.session.add(
            UserSkill(user_id=indie.id, skill_id=self.python.id, status="fully_verified")
        )

        # Create 2 linked students first (below min_group_size=3 -> hidden)
        linked = []
        for idx in range(2):
            u, _ = register_user(
                email=f"cohort_{idx}@college.edu",
                password="StrongPassword123",
                role="student",
                student_type="college",
                college_name="XYZ College",
            )
            linked.append(u)
            db.session.add(
                UserSkill(user_id=u.id, skill_id=self.python.id, status="tested")
            )

        college = College.query.filter_by(name="XYZ College").one()
        college.joined = True
        college.min_group_size = 3
        db.session.commit()

        self._login("dean@college.edu")
        hidden_resp = self.client.get(f"/api/college/analytics?college_id={college.id}")
        self.assertEqual(hidden_resp.status_code, 200)
        hidden_data = hidden_resp.get_json()
        self.assertFalse(hidden_data["visible"])
        self.assertEqual(hidden_data["linked_students"], 2)
        self.assertIsNone(hidden_data["charts"])

        # Add 3rd linked student -> threshold met -> aggregate analytics visible, zero PII
        u3, _ = register_user(
            email="cohort_2@college.edu",
            password="StrongPassword123",
            role="student",
            student_type="college",
            college_name="XYZ College",
        )
        db.session.add(
            UserSkill(user_id=u3.id, skill_id=self.flask.id, status="evidence_backed")
        )
        db.session.commit()

        vis_resp = self.client.get(f"/api/college/analytics?college_id={college.id}")
        self.assertEqual(vis_resp.status_code, 200)
        vis_data = vis_resp.get_json()
        self.assertTrue(vis_data["visible"])
        self.assertEqual(vis_data["kpis"]["linked_students"], 3)
        self.assertEqual(vis_data["kpis"]["total_verified_skills"], 3)
        self.assertNotIn(b"cohort_0@college.edu", vis_resp.data)
        self.assertNotIn(b"indie_only@example.com", vis_resp.data)

        page = self.client.get(f"/college/dashboard?college_id={college.id}")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"statusChart", page.data)


if __name__ == "__main__":
    unittest.main()
