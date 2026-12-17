"""Step 6 tests for assessments, proctoring events, GitHub, certificates, and projects."""

import io
import tempfile
import unittest

from app import create_app
from app.auth.services import register_user
from app.config import TestingConfig
from app.extensions import db
from app.integrity.models import IntegrityFlag
from app.skills.models import Skill, UserSkill
from app.skills.services import seed_skill_ontology


class EvidenceModulesTests(unittest.TestCase):
    def setUp(self):
        self._tmp_instance = tempfile.TemporaryDirectory()
        self.app = create_app(TestingConfig)
        self.app.instance_path = self._tmp_instance.name
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        seed_skill_ontology()

        self.student, _ = register_user(
            email="evidence_student@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
        )
        self.python_skill = Skill.query.filter_by(name="Python").one()
        self.docker_skill = Skill.query.filter_by(name="Docker").one()

        self.client.post(
            "/login",
            data={
                "email": "evidence_student@example.com",
                "password": "StrongPassword123",
            },
        )

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self._tmp_instance.cleanup()

    def test_assessment_tab_switch_warning_then_skip_without_punishment(self):
        page = self.client.get(f"/student/test/{self.python_skill.id}")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Timed Skill Assessment", page.data)

        ev1 = self.client.post(
            f"/api/assessments/{self.python_skill.id}/event",
            json={"event_type": "tab_change"},
        ).get_json()
        self.assertFalse(ev1["should_skip"])
        self.assertIn("warning", ev1["warning"].lower())

        ev2 = self.client.post(
            f"/api/assessments/{self.python_skill.id}/event",
            json={"event_type": "tab_change"},
        ).get_json()
        self.assertTrue(ev2["should_skip"])

        submit_resp = self.client.post(
            f"/api/assessments/{self.python_skill.id}/submit",
            json={
                "mcq_answers": {"q1": 1, "q2": 1, "q3": 1},
                "coding_answer": "def solve(items):\n    return sum(1 for x in items if x > 0)\n",
                "skipped": True,
            },
        )
        self.assertEqual(submit_resp.status_code, 200)
        data = submit_resp.get_json()
        self.assertFalse(data["accepted"])
        self.assertTrue(data["flagged"])
        self.assertTrue(data["retry_allowed"])

        us = db.session.get(UserSkill, (self.student.id, self.python_skill.id))
        self.assertEqual(us.status, "unverified")
        self.assertEqual(
            IntegrityFlag.query.filter_by(
                evidence_id=data["evidence_id"], check_type="tab_switch"
            ).count(),
            1,
        )

    def test_assessment_pass_advances_unverified_to_tested(self):
        self.client.get(f"/student/test/{self.python_skill.id}")
        resp = self.client.post(
            f"/api/assessments/{self.python_skill.id}/submit",
            json={
                "mcq_answers": {"q1": 1, "q2": 1, "q3": 1},
                "coding_answer": (
                    "def solve(items):\n"
                    "    count = 0\n"
                    "    for x in items:\n"
                    "        if x > 0:\n"
                    "            count += 1\n"
                    "    return count\n"
                ),
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["accepted"])
        self.assertEqual(data["score"], 100.0)
        self.assertEqual(data["status_transition"]["new_status"], "tested")

        us = db.session.get(UserSkill, (self.student.id, self.python_skill.id))
        self.assertEqual(us.status, "tested")

    def test_github_commit_analysis_and_ownership_checks(self):
        good_commits = [
            {"sha": "1", "author_login": "alice", "timestamp": "2026-10-01T10:00:00Z", "changes": 40},
            {"sha": "2", "author_login": "alice", "timestamp": "2026-10-03T12:00:00Z", "changes": 55},
            {"sha": "3", "author_login": "alice", "timestamp": "2026-10-06T09:30:00Z", "changes": 35},
            {"sha": "4", "author_login": "alice", "timestamp": "2026-10-08T16:15:00Z", "changes": 30},
        ]
        ok_resp = self.client.post(
            "/api/evidence/github",
            json={
                "skill_id": self.docker_skill.id,
                "repo_full_name": "alice/docker-service",
                "github_login": "alice",
                "commits": good_commits,
            },
        )
        self.assertEqual(ok_resp.status_code, 201)
        ok_data = ok_resp.get_json()
        self.assertTrue(ok_data["accepted"])
        self.assertEqual(ok_data["analysis"]["commit_count"], 4)
        self.assertEqual(ok_data["analysis"]["ownership_ratio"], 1.0)
        self.assertGreater(ok_data["analysis"]["time_spread_days"], 5.0)

        suspicious_commits = [
            {"sha": "a", "author_login": "someone_else", "timestamp": "2026-10-01T10:00:00Z", "changes": 500},
            {"sha": "b", "author_login": "alice", "timestamp": "2026-10-01T10:10:00Z", "changes": 5},
        ]
        flag_resp = self.client.post(
            "/api/evidence/github",
            json={
                "skill_id": self.docker_skill.id,
                "repo_full_name": "someone_else/copied-repo",
                "github_login": "alice",
                "commits": suspicious_commits,
            },
        )
        self.assertEqual(flag_resp.status_code, 201)
        flag_data = flag_resp.get_json()
        self.assertFalse(flag_data["accepted"])
        self.assertGreaterEqual(len(flag_data["analysis"]["flags"]), 1)

    def test_certificate_upload_and_manual_project_matching(self):
        bad_cert = self.client.post(
            "/api/evidence/certificate",
            data={
                "skill_id": self.python_skill.id,
                "title": "Malware",
                "file": (io.BytesIO(b"mz"), "bad.exe"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_cert.status_code, 400)

        good_cert = self.client.post(
            "/api/evidence/certificate",
            data={
                "skill_id": self.python_skill.id,
                "title": "Python & Flask Backend Certificate",
                "issuer": "NPTEL",
                "file": (
                    io.BytesIO(b"Completed Python, Flask, PostgreSQL, and Docker modules."),
                    "certificate.txt",
                ),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(good_cert.status_code, 201)
        cert_data = good_cert.get_json()
        self.assertTrue(cert_data["accepted"])
        matched_names = {m["skill_name"] for m in cert_data["matched_skills"]}
        self.assertIn("Python", matched_names)
        self.assertIn("Flask", matched_names)

        bad_proj = self.client.post(
            "/api/evidence/project",
            json={
                "skill_id": self.python_skill.id,
                "title": "API",
                "description": "Built REST APIs using Flask and SQL.",
                "project_url": "ftp://invalid.example.com",
            },
        )
        self.assertEqual(bad_proj.status_code, 400)

        good_proj = self.client.post(
            "/api/evidence/project",
            json={
                "skill_id": self.python_skill.id,
                "title": "SkillProof Engine",
                "description": "Built REST APIs with Python, Flask, Docker, and PostgreSQL.",
                "project_url": "https://github.com/alice/skillproof-engine",
            },
        )
        self.assertEqual(good_proj.status_code, 201)
        proj_data = good_proj.get_json()
        self.assertTrue(proj_data["accepted"])
        proj_matched = {m["skill_name"] for m in proj_data["matched_skills"]}
        self.assertIn("Python", proj_matched)
        self.assertIn("Docker", proj_matched)


if __name__ == "__main__":
    unittest.main()
