"""Step 3 tests for authentication, optional college linking, and role decorators."""

import unittest

from app import create_app
from app.auth.models import College, StudentProfile, User
from app.config import TestingConfig
from app.extensions import db


class AuthAndOnboardingTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_independent_learner_signup_and_dashboard(self):
        resp = self.client.post(
            "/signup",
            data={
                "email": "indie@example.com",
                "password": "StrongPassword123",
                "role": "student",
                "student_type": "independent",
                "college_name": "",
                "city_or_state": "Pune, Maharashtra",
                "username": "indie_dev",
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Independent learner", resp.data)
        self.assertIn(b"Pune, Maharashtra", resp.data)
        self.assertIn(b"Self-declared (city/state level only", resp.data)

        user = User.query.filter_by(email="indie@example.com").one()
        profile = db.session.get(StudentProfile, user.id)
        self.assertEqual(profile.account_type, "independent")
        self.assertIsNone(profile.college_id)
        self.assertEqual(profile.location_source, "self_declared")

    def test_unjoined_college_shows_not_verified_label(self):
        resp = self.client.post(
            "/signup",
            data={
                "email": "college_student@example.com",
                "password": "StrongPassword123",
                "role": "student",
                "student_type": "college",
                "college_name": "XYZ Engineering College",
                "city_or_state": "Pune",
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"XYZ Engineering College", resp.data)
        self.assertIn(b"Not verified by college", resp.data)

        college = College.query.filter_by(name="XYZ Engineering College").one()
        self.assertFalse(college.joined)

        college.joined = True
        db.session.commit()

        dash = self.client.get("/student/dashboard")
        self.assertEqual(dash.status_code, 200)
        self.assertIn(b"Verified by college", dash.data)

    def test_student_onboarding_update(self):
        self.client.post(
            "/signup",
            data={
                "email": "learner2@example.com",
                "password": "StrongPassword123",
                "role": "student",
                "student_type": "independent",
            },
        )
        resp = self.client.post(
            "/student/onboarding",
            data={
                "student_type": "college",
                "college_name": "Alpha Institute of Technology",
                "city_or_state": "Pune, MH",
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Alpha Institute of Technology", resp.data)
        self.assertIn(b"Not verified by college", resp.data)
        self.assertIn(b"Pune, MH", resp.data)

    def test_login_logout_and_duplicate_email(self):
        self.client.post(
            "/signup",
            data={
                "email": "dup@example.com",
                "password": "StrongPassword123",
                "role": "student",
                "student_type": "independent",
            },
        )
        self.client.post("/logout")

        dup_resp = self.client.post(
            "/signup",
            data={
                "email": "dup@example.com",
                "password": "StrongPassword123",
                "role": "student",
                "student_type": "independent",
            },
        )
        self.assertEqual(dup_resp.status_code, 400)
        self.assertIn(b"already exists", dup_resp.data)

        bad_login = self.client.post(
            "/login",
            data={"email": "dup@example.com", "password": "WrongPassword"},
        )
        self.assertEqual(bad_login.status_code, 401)

        ok_login = self.client.post(
            "/login?next=https://evil.example/phish",
            data={"email": "dup@example.com", "password": "StrongPassword123"},
            follow_redirects=False,
        )
        self.assertEqual(ok_login.status_code, 302)
        self.assertTrue(ok_login.headers["Location"].endswith("/student/dashboard"))

    def test_role_decorators_protect_student_recruiter_and_college_routes(self):
        for path in (
            "/student/dashboard",
            "/student/onboarding",
            "/recruiter/search",
            "/college/dashboard",
        ):
            unauth = self.client.get(path)
            self.assertEqual(unauth.status_code, 302)
            self.assertIn("/login", unauth.headers["Location"])

        # Student role
        self.client.post(
            "/signup",
            data={
                "email": "stud@example.com",
                "password": "StrongPassword123",
                "role": "student",
                "student_type": "independent",
            },
        )
        self.assertEqual(self.client.get("/student/dashboard").status_code, 200)
        self.assertEqual(self.client.get("/recruiter/search").status_code, 403)
        self.assertEqual(self.client.get("/college/dashboard").status_code, 403)
        self.client.post("/logout")

        # Recruiter role
        self.client.post(
            "/signup",
            data={
                "email": "recruiter@example.com",
                "password": "StrongPassword123",
                "role": "recruiter",
            },
        )
        self.assertEqual(self.client.get("/recruiter/search").status_code, 200)
        self.assertEqual(self.client.get("/student/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/college/dashboard").status_code, 403)
        self.client.post("/logout")

        # College admin role
        self.client.post(
            "/signup",
            data={
                "email": "admin@example.com",
                "password": "StrongPassword123",
                "role": "college_admin",
            },
        )
        self.assertEqual(self.client.get("/college/dashboard").status_code, 200)
        self.assertEqual(self.client.get("/student/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/recruiter/search").status_code, 403)

    def test_csrf_enforced_when_enabled(self):
        class CsrfTestingConfig(TestingConfig):
            WTF_CSRF_ENABLED = True

        csrf_app = create_app(CsrfTestingConfig)
        csrf_client = csrf_app.test_client()
        with csrf_app.app_context():
            db.create_all()
            resp = csrf_client.post(
                "/signup",
                data={
                    "email": "nocsrf@example.com",
                    "password": "StrongPassword123",
                    "role": "student",
                },
            )
            self.assertEqual(resp.status_code, 400)
            db.session.remove()
            db.drop_all()


if __name__ == "__main__":
    unittest.main()
