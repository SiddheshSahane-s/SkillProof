"""Tests for updated product UX, Pune leaderboard, indentation checks, and Profile Settings."""

import io
import tempfile
import unittest

from app import create_app
from app.auth.models import StudentProfile
from app.auth.services import register_user
from app.config import TestingConfig
from app.evidence.services import evaluate_coding_submission
from app.extensions import db
from app.skills.models import Skill, UserSkill
from app.skills.services import seed_skill_ontology


class ProductUpdateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.app = create_app(TestingConfig)
        self.app.instance_path = self._tmp.name
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        seed_skill_ontology()

        self.python = Skill.query.filter_by(name="Python").one()
        self.sql = Skill.query.filter_by(name="SQL").one()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self._tmp.cleanup()

    def test_home_page_is_product_focused_and_login_has_role_radios(self):
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertNotIn(b"EE-02", home.data)
        self.assertNotIn(b"Zero Punishment", home.data)

        login_page = self.client.get("/login")
        self.assertEqual(login_page.status_code, 200)
        self.assertIn(b'value="student"', login_page.data)
        self.assertIn(b'value="college_admin"', login_page.data)
        self.assertIn(b'value="recruiter"', login_page.data)

        register_user(
            email="role_check@example.com",
            password="StrongPassword123",
            role="student",
            username="role_checker",
        )
        wrong_role = self.client.post(
            "/login",
            data={
                "role": "recruiter",
                "email": "role_check@example.com",
                "password": "StrongPassword123",
            },
        )
        self.assertEqual(wrong_role.status_code, 401)
        self.assertIn(b"registered as Student", wrong_role.data)

    def test_coding_indentation_checks(self):
        tab_code = "def solve(items):\n\treturn len(items)\n"
        res_tab = evaluate_coding_submission(tab_code)
        self.assertFalse(res_tab["passed"])
        self.assertIn("IndentationError", res_tab["reason"])

        bad_spaces = "def solve(items):\n  return len(items)\n"
        res_spaces = evaluate_coding_submission(bad_spaces)
        self.assertFalse(res_spaces["passed"])
        self.assertIn("multiple of 4 spaces", res_spaces["reason"])

    def test_evidence_restricts_to_my_skills_and_profile_settings_edits_all_fields(self):
        student, _ = register_user(
            email="ux_student@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
            username="ux_dev",
            full_name="Aarav Kulkarni",
            area="Kothrud",
        )
        self.client.post(
            "/login",
            data={"email": "ux_student@example.com", "password": "StrongPassword123"},
        )

        # Dashboard renders Chart.js canvases & Profile Settings link
        dash = self.client.get("/student/dashboard")
        self.assertEqual(dash.status_code, 200)
        self.assertIn(b"studentStatusChart", dash.data)
        self.assertIn(b"studentCategoryChart", dash.data)
        self.assertIn(b"Aarav Kulkarni", dash.data)

        # My Skills renders points per verification method
        skills_page = self.client.get("/student/skills")
        self.assertEqual(skills_page.status_code, 200)
        self.assertIn(b"Points Per Verification Method", skills_page.data)

        # Before adding skills, evidence page prompts user to add skills first
        ev_empty = self.client.get("/student/evidence")
        self.assertEqual(ev_empty.status_code, 200)
        self.assertIn(b"No skills in My Skills yet", ev_empty.data)

        # Add Python only; SQL must NOT be selectable or accepted via form
        db.session.add(UserSkill(user_id=student.id, skill_id=self.python.id, status="tested"))
        db.session.commit()

        ev_page = self.client.get("/student/evidence")
        self.assertIn(b"Python (Programming)", ev_page.data)
        self.assertNotIn(b"SQL (Data)", ev_page.data)

        blocked = self.client.post(
            "/student/evidence/project",
            data={
                "skill_id": self.sql.id,
                "title": "SQL Engine",
                "description": "Implemented query planner in SQL and Python.",
            },
            follow_redirects=True,
        )
        self.assertIn(b"add this skill in My Skills", blocked.data)

        # Submit Python project -> redirects to 3-question viva (70/100+) and awards points on pass
        proj_resp = self.client.post(
            "/student/evidence/project",
            data={
                "skill_id": self.python.id,
                "title": "Async Task Runner",
                "description": "Modular Python task queue with worker pool, retries, and full unit tests.",
            },
            follow_redirects=False,
        )
        self.assertEqual(proj_resp.status_code, 302)
        self.assertIn("/student/viva/", proj_resp.headers["Location"])

        integrity_page = self.client.get("/student/integrity")
        self.assertEqual(integrity_page.status_code, 200)
        self.assertIn(b"Python \xe2\x80\x94 Project (Async Task Runner)", integrity_page.data)

        # Profile settings edits name, bio, area, avatar, github, linkedin
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        prof_resp = self.client.post(
            "/student/profile",
            data={
                "has_opt_in_field": "1",
                "full_name": "Aarav S. Kulkarni",
                "username": "aarav_pune",
                "bio": "Backend engineer in Pune.",
                "student_type": "college",
                "college_name": "XYZ Engineering College",
                "state": "Maharashtra",
                "district": "Pune",
                "area": "Baner",
                "github_username": "aarav-k",
                "linkedin_url": "https://linkedin.com/in/aarav-k",
                "leaderboard_opt_in": "y",
                "avatar": (io.BytesIO(png_bytes), "photo.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(prof_resp.status_code, 200)
        self.assertIn(b"Aarav S. Kulkarni", prof_resp.data)

        prof = db.session.get(StudentProfile, student.id)
        self.assertEqual(prof.area, "Baner")
        self.assertEqual(prof.district, "Pune")
        self.assertEqual(prof.state, "Maharashtra")
        self.assertIsNotNone(prof.avatar_filename)

    def test_certificate_strict_validation_manual_project_files_and_distinct_questions(self):
        from app.evidence.models import Evidence
        from app.evidence.services import get_assessment_for_skill
        from app.integrity.services import generate_viva_questions

        # Distinct skill-personalized questions even in deterministic fallback
        py_spec = get_assessment_for_skill(self.python.id, use_llm=False)
        sql_spec = get_assessment_for_skill(self.sql.id, use_llm=False)
        self.assertNotEqual(py_spec["questions"][0]["prompt"], sql_spec["questions"][0]["prompt"])
        self.assertIn("Python", py_spec["questions"][0]["prompt"])
        self.assertIn("SQL", sql_spec["questions"][0]["prompt"])

        student, _ = register_user(
            email="cert_check@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
            username="cert_checker",
        )
        db.session.add(UserSkill(user_id=student.id, skill_id=self.python.id, status="tested"))
        db.session.commit()
        self.client.post(
            "/login",
            data={"email": "cert_check@example.com", "password": "StrongPassword123"},
        )

        # Unrelated certificate text rejected by strict certificate validation
        bad_cert = self.client.post(
            "/student/evidence/certificate",
            data={
                "skill_id": self.python.id,
                "title": "Cooking Recipe",
                "issuer": "Random Blog",
                "file": (io.BytesIO(b"Bake a chocolate cake for 30 minutes at 180C."), "cake.txt"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(bad_cert.status_code, 200)
        self.assertIn(b"Certificate verification failed", bad_cert.data)
        self.assertEqual(Evidence.query.filter_by(user_id=student.id, type="certificate").count(), 0)

        # Matching certificate passes initial check, stays unaccepted until viva passes
        ok_cert = self.client.post(
            "/student/evidence/certificate",
            data={
                "skill_id": self.python.id,
                "title": "Python Mastery",
                "issuer": "NPTEL",
                "file": (io.BytesIO(b"Certificate awarded for completing Python Programming."), "py_cert.txt"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        self.assertEqual(ok_cert.status_code, 302)
        self.assertIn("/student/viva/", ok_cert.headers["Location"])
        cert_ev = Evidence.query.filter_by(user_id=student.id, type="certificate").one()
        self.assertFalse(cert_ev.accepted)

        # Manual project with uploaded code files feeds directly into viva generation
        proj_resp = self.client.post(
            "/student/evidence/project",
            data={
                "skill_id": self.python.id,
                "title": "Rate Limiter Service",
                "description": "Implemented token bucket rate limiter in Python.",
                "project_files": [
                    (
                        io.BytesIO(b"def consume_token(bucket, rate):\n    return max(0, bucket - rate)\n"),
                        "limiter.py",
                    )
                ],
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        self.assertEqual(proj_resp.status_code, 302)
        proj_ev = Evidence.query.filter_by(user_id=student.id, type="project").one()
        self.assertIn("limiter.py", (proj_ev.payload or {}).get("files", {}))
        viva_data, err = generate_viva_questions(student.id, proj_ev.id, use_llm=False)
        self.assertIsNone(err)
        self.assertTrue(any("consume_token" in q["question"] or "limiter.py" in q["question"] for q in viva_data["questions"]))

    def test_custom_role_passport_matching(self):
        from app.gap_engine.models import Job, JobSkill
        from app.passport.models import Passport
        from app.passport.services import build_passport_report, create_passport

        ml_skill = Skill.query.filter_by(name="Machine Learning").one()
        react_skill = Skill.query.filter_by(name="React").one()

        student, _ = register_user(
            email="pydev_match@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
            username="pydev_match",
        )
        db.session.add_all([
            UserSkill(user_id=student.id, skill_id=self.python.id, status="fully_verified"),
            UserSkill(user_id=student.id, skill_id=react_skill.id, status="tested"),
        ])

        backend_job = Job(title="Backend Engineer", domain="Backend", raw_text="Python and SQL backend role")
        ml_job = Job(title="Machine Learning Engineer", domain="AI/ML", raw_text="Python and Machine Learning ML role")
        db.session.add_all([backend_job, ml_job])
        db.session.flush()
        db.session.add_all([
            JobSkill(job_id=backend_job.id, skill_id=self.python.id, confidence=1.0),
            JobSkill(job_id=backend_job.id, skill_id=self.sql.id, confidence=1.0),
            JobSkill(job_id=ml_job.id, skill_id=self.python.id, confidence=1.0),
            JobSkill(job_id=ml_job.id, skill_id=ml_skill.id, confidence=1.0),
        ])
        db.session.commit()

        passport, err = create_passport(student.id, job_ref="python developer")
        self.assertIsNone(err)
        report = build_passport_report(passport, apply_visibility=False)
        # "python developer" maps to Backend Engineer only, never pulling ML Engineer skills
        self.assertEqual(report["jobs_analyzed"], 1)
        self.assertEqual(report["match_score_pct"], 50.0)
        gap_names = {g["skill_name"] for g in report["gaps"]}
        self.assertIn("SQL", gap_names)
        self.assertNotIn("Machine Learning", gap_names)

        # Job-matched verified skills separated from outside-role skills (React)
        self.assertEqual([s["skill_name"] for s in report["job_matched_skills"]], ["Python"])
        self.assertEqual([s["skill_name"] for s in report["additional_skills"]], ["React"])

        # Hiding other_skills keeps only role-required verified skills
        passport.hidden_items = ["other_skills"]
        db.session.commit()
        filtered = build_passport_report(passport, apply_visibility=True)
        self.assertEqual([s["skill_name"] for s in filtered["verified_skills"]], ["Python"])

    def test_college_admins_have_separate_profiles_and_cannot_switch_colleges(self):
        from app.auth.models import College, User

        # College admin signup via form requires college_name
        missing_col = self.client.post(
            "/signup",
            data={
                "email": "nocollege@edu.org",
                "password": "StrongPassword123",
                "role": "college_admin",
                "require_college_name": "1",
                "college_name": "",
            },
        )
        self.assertEqual(missing_col.status_code, 400)

        # Register College Admin #1 for XYZ Engineering College
        r1 = self.client.post(
            "/signup",
            data={
                "email": "dean@xyzcollege.edu",
                "password": "StrongPassword123",
                "role": "college_admin",
                "require_college_name": "1",
                "college_name": "XYZ Engineering College",
            },
            follow_redirects=False,
        )
        self.assertEqual(r1.status_code, 302)
        self.client.post("/logout")

        # Register College Admin #2 for Alpha Institute of Technology
        r2 = self.client.post(
            "/signup",
            data={
                "email": "dean@alphatech.edu",
                "password": "StrongPassword123",
                "role": "college_admin",
                "require_college_name": "1",
                "college_name": "Alpha Institute of Technology",
            },
            follow_redirects=False,
        )
        self.assertEqual(r2.status_code, 302)
        self.client.post("/logout")

        xyz_col = College.query.filter_by(name="XYZ Engineering College").one()
        alpha_col = College.query.filter_by(name="Alpha Institute of Technology").one()
        admin_xyz = User.query.filter_by(email="dean@xyzcollege.edu").one()
        admin_alpha = User.query.filter_by(email="dean@alphatech.edu").one()
        self.assertEqual(admin_xyz.college_id, xyz_col.id)
        self.assertEqual(admin_alpha.college_id, alpha_col.id)

        # Log in as XYZ admin: sees only XYZ, no global college switcher dropdown, 403 on Alpha
        self.client.post(
            "/login",
            data={"role": "college_admin", "email": "dean@xyzcollege.edu", "password": "StrongPassword123"},
        )
        dash = self.client.get("/college/dashboard")
        self.assertEqual(dash.status_code, 200)
        self.assertIn(b"XYZ Engineering College", dash.data)
        self.assertNotIn(b"Alpha Institute of Technology", dash.data)
        self.assertNotIn(b'<select name="college_id"', dash.data)

        forbidden_dash = self.client.get(f"/college/dashboard?college_id={alpha_col.id}")
        self.assertEqual(forbidden_dash.status_code, 403)
        forbidden_api = self.client.get(f"/api/college/analytics?college_id={alpha_col.id}")
        self.assertEqual(forbidden_api.status_code, 403)

        # Own College Profile page loads cleanly and blocks renaming onto another college
        prof_get = self.client.get("/college/profile")
        self.assertEqual(prof_get.status_code, 200)
        self.assertIn(b"XYZ Engineering College", prof_get.data)
        clash_post = self.client.post(
            "/college/profile",
            data={"college_name": "Alpha Institute of Technology", "min_group_size": "5"},
        )
        self.assertEqual(clash_post.status_code, 400)
        self.assertIn(b"Another college already uses that name", clash_post.data)

    def test_fictional_college_csv_profiles_and_interactive_ui(self):
        import csv
        from pathlib import Path

        csv_path = Path("data/simulated_profiles.csv")
        self.assertTrue(csv_path.exists())
        with csv_path.open(encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        login_genuine = [r for r in rows if r["profile_usage"] == "login_genuine"]
        simulated = [r for r in rows if r["profile_usage"] == "simulation_only"]
        self.assertEqual(len(login_genuine), 3)
        self.assertGreaterEqual(len(simulated), 50)
        # Ensure real college names are absent from CSV
        raw_csv = csv_path.read_text(encoding="utf-8").lower()
        for real_name in ("pict", "coep", "bharati vidyapeeth", "bvcoe", "viit"):
            self.assertNotIn(real_name, raw_csv)

        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn(b"animations.css", home.data)
        self.assertIn(b"ui_effects.js", home.data)
        self.assertIn(b"hero-preview-tabs", home.data)

        login = self.client.get("/login")
        self.assertEqual(login.status_code, 200)
        self.assertIn(b"aarav.deshmukh@xyzcollege.edu", login.data)
        self.assertIn(b"meera.kulkarni@xyzcollege.edu", login.data)


if __name__ == "__main__":
    unittest.main()
