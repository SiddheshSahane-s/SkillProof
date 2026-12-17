"""Step 10 tests for Skill Passport creation, signed tokens, QR, visibility, and PDF export."""

import unittest

from app import create_app
from app.auth.services import register_user
from app.config import TestingConfig
from app.evidence.models import Evidence
from app.extensions import db
from app.gap_engine.models import Job, JobSkill
from app.passport.models import Passport
from app.skills.models import Skill, UserSkill
from app.skills.services import seed_skill_ontology


class PassportTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        seed_skill_ontology()

        self.student, _ = register_user(
            email="passport_student@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
            city_or_state="Pune, Maharashtra",
            username="passport_pro",
        )
        self.python = Skill.query.filter_by(name="Python").one()
        self.sql = Skill.query.filter_by(name="SQL").one()

        # Python is verified (tested); SQL is unverified (must be excluded from passport)
        db.session.add_all(
            [
                UserSkill(user_id=self.student.id, skill_id=self.python.id, status="tested"),
                UserSkill(user_id=self.student.id, skill_id=self.sql.id, status="unverified"),
            ]
        )
        ev_py = Evidence(
            user_id=self.student.id,
            skill_id=self.python.id,
            type="assessment",
            payload={"score": 92},
            accepted=True,
        )
        job = Job(title="Data Analyst", domain="Data", raw_text="Python and SQL")
        db.session.add_all([ev_py, job])
        db.session.flush()
        db.session.add_all(
            [
                JobSkill(job_id=job.id, skill_id=self.python.id, confidence=1.0),
                JobSkill(job_id=job.id, skill_id=self.sql.id, confidence=1.0),
            ]
        )
        db.session.commit()

        self.client.post(
            "/login",
            data={
                "email": "passport_student@example.com",
                "password": "StrongPassword123",
            },
        )

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_create_passport_public_live_verify_and_tamper_rejection(self):
        create_resp = self.client.post(
            "/student/passport",
            data={"job_ref": "Data Analyst"},
            follow_redirects=True,
        )
        self.assertEqual(create_resp.status_code, 200)
        self.assertIn(b"data:image/png;base64,", create_resp.data)

        passport = Passport.query.filter_by(user_id=self.student.id).one()

        # Log out to verify public /verify/<token> requires no authentication
        self.client.post("/logout")

        verify_resp = self.client.get(f"/verify/{passport.token}")
        self.assertEqual(verify_resp.status_code, 200)
        self.assertIn(b"passport_pro", verify_resp.data)
        self.assertIn(b"Live Signature Verified", verify_resp.data)
        # Python is verified -> shown in Verified Skills; SQL is unverified -> shown only in Remaining Role Gaps (Match Score 20.0%)
        self.assertIn(b"Match Score:", verify_resp.data)
        self.assertIn(b"20.0%", verify_resp.data)
        self.assertIn(b"Python", verify_resp.data)

        # Live DB check: upgrading Python to fully_verified updates /verify/<token> match score to 50.0%
        us_py = db.session.get(UserSkill, (self.student.id, self.python.id))
        us_py.status = "fully_verified"
        db.session.commit()

        live_resp = self.client.get(f"/verify/{passport.token}")
        self.assertEqual(live_resp.status_code, 200)
        self.assertIn(b"50.0%", live_resp.data)

        # Tampered token must fail cleanly with 404
        bad_resp = self.client.get(f"/verify/{passport.token}tampered")
        self.assertEqual(bad_resp.status_code, 404)
        self.assertIn(b"Invalid or Tampered Passport Token", bad_resp.data)

    def test_visibility_controls_and_pdf_export(self):
        self.client.post("/student/passport", data={"job_ref": "Data Analyst"})
        passport = Passport.query.filter_by(user_id=self.student.id).one()

        vis_resp = self.client.post(
            f"/student/passport/{passport.id}/visibility",
            data={"hidden_items": [f"skill:{self.python.id}", "gaps", "points"]},
            follow_redirects=True,
        )
        self.assertEqual(vis_resp.status_code, 200)

        pdf_resp = self.client.get(f"/student/passport/{passport.id}/pdf")
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp.mimetype, "application/pdf")
        self.assertTrue(pdf_resp.data.startswith(b"%PDF-"))

        self.client.post("/logout")
        public_resp = self.client.get(f"/verify/{passport.token}")
        self.assertEqual(public_resp.status_code, 200)
        self.assertIn(b"No visible verified skills on this passport.", public_resp.data)
        self.assertNotIn(b"Remaining Role Gaps", public_resp.data)

        pub_pdf = self.client.get(f"/verify/{passport.token}/pdf")
        self.assertEqual(pub_pdf.status_code, 200)
        self.assertTrue(pub_pdf.data.startswith(b"%PDF-"))


if __name__ == "__main__":
    unittest.main()
