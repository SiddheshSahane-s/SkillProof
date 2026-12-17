"""Step 5 tests for student skill profiles and verification state machine."""

import unittest

from app import create_app
from app.auth.services import register_user
from app.config import TestingConfig
from app.evidence.models import Evidence
from app.extensions import db
from app.skills.models import Skill, UserSkill
from app.skills.services import (
    get_student_dashboard_summary,
    seed_skill_ontology,
    transition_skill_status,
)


class SkillsStatusFlowTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        seed_skill_ontology()

        self.student, _ = register_user(
            email="student_skills@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
        )
        self.docker = Skill.query.filter_by(name="Docker").one()
        self.linux = Skill.query.filter_by(name="Linux").one()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _login_student(self):
        self.client.post(
            "/login",
            data={
                "email": "student_skills@example.com",
                "password": "StrongPassword123",
            },
        )

    def test_add_skill_starts_unverified_and_renders_timeline(self):
        unauth = self.client.get("/student/skills")
        self.assertEqual(unauth.status_code, 302)

        self._login_student()
        resp = self.client.post(
            "/student/skills",
            data={"skill_id": self.docker.id},
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Skill added as Unverified", resp.data)
        self.assertIn(b"Docker", resp.data)
        self.assertIn(b"Linux (Unverified)", resp.data)
        self.assertIn(b"Evidence-backed", resp.data)
        self.assertIn(b"Fully verified", resp.data)

        us = db.session.get(UserSkill, (self.student.id, self.docker.id))
        self.assertEqual(us.status, "unverified")

        summary = get_student_dashboard_summary(self.student.id)
        self.assertEqual(summary["total_skills"], 1)
        self.assertEqual(summary["verified_count"], 0)

    def test_state_machine_requires_accepted_evidence_and_no_skipping(self):
        db.session.add(
            UserSkill(
                user_id=self.student.id,
                skill_id=self.docker.id,
                status="unverified",
            )
        )
        db.session.commit()

        # 1. Even an accepted GitHub repo cannot jump straight from unverified -> evidence_backed
        repo_before_test = Evidence(
            user_id=self.student.id,
            skill_id=self.docker.id,
            type="github",
            payload={"repo_url": "https://github.com/u/docker-lab", "viva_passed": True},
            accepted=True,
        )
        db.session.add(repo_before_test)
        db.session.commit()

        res = transition_skill_status(
            self.student.id, self.docker.id, trigger_evidence=repo_before_test
        )
        self.assertFalse(res["changed"])
        self.assertEqual(res["new_status"], "unverified")

        # 2. Flagged / unaccepted assessment leaves status unchanged (no punishment)
        flagged_assessment = Evidence(
            user_id=self.student.id,
            skill_id=self.docker.id,
            type="assessment",
            payload={"score": 85},
            accepted=False,
        )
        db.session.add(flagged_assessment)
        db.session.commit()

        res = transition_skill_status(
            self.student.id, self.docker.id, trigger_evidence=flagged_assessment
        )
        self.assertFalse(res["changed"])
        self.assertEqual(res["new_status"], "unverified")

        # 3. Accepted assessment moves unverified -> tested (and since accepted repo+viva already exists? No, check strict step!)
        # Clear earlier repo so we verify each step explicitly one at a time
        db.session.delete(repo_before_test)
        db.session.commit()

        passed_assessment = Evidence(
            user_id=self.student.id,
            skill_id=self.docker.id,
            type="assessment",
            payload={"score": 90},
            accepted=True,
        )
        db.session.add(passed_assessment)
        db.session.commit()

        res = transition_skill_status(
            self.student.id, self.docker.id, trigger_evidence=passed_assessment
        )
        self.assertTrue(res["changed"])
        self.assertEqual(res["previous_status"], "unverified")
        self.assertEqual(res["new_status"], "tested")

        # 4. Accepted repo WITHOUT viva does not advance tested -> evidence_backed
        repo_no_viva = Evidence(
            user_id=self.student.id,
            skill_id=self.docker.id,
            type="github",
            payload={"repo_url": "https://github.com/u/repo-1", "viva_passed": False},
            accepted=True,
        )
        db.session.add(repo_no_viva)
        db.session.commit()

        res = transition_skill_status(
            self.student.id, self.docker.id, trigger_evidence=repo_no_viva
        )
        self.assertFalse(res["changed"])
        self.assertEqual(res["new_status"], "tested")

        # 5. Flagged viva / rejected repo leaves status tested
        rejected_repo = Evidence(
            user_id=self.student.id,
            skill_id=self.docker.id,
            type="github",
            payload={"repo_url": "https://github.com/u/copied", "viva_passed": True},
            accepted=False,
        )
        db.session.add(rejected_repo)
        db.session.commit()

        res = transition_skill_status(
            self.student.id,
            self.docker.id,
            trigger_evidence=rejected_repo,
            passed_viva=True,
        )
        self.assertFalse(res["changed"])
        self.assertEqual(res["new_status"], "tested")

        # 6. Accepted repo + passed viva advances tested -> evidence_backed (and stops there)
        res = transition_skill_status(
            self.student.id,
            self.docker.id,
            trigger_evidence=repo_no_viva,
            passed_viva=True,
        )
        self.assertTrue(res["changed"])
        self.assertEqual(res["previous_status"], "tested")
        self.assertEqual(res["new_status"], "evidence_backed")

        # 7. Second independent accepted source (certificate) advances evidence_backed -> fully_verified
        cert = Evidence(
            user_id=self.student.id,
            skill_id=self.docker.id,
            type="certificate",
            payload={"certificate_id": "CERT-42"},
            accepted=True,
        )
        db.session.add(cert)
        db.session.commit()

        res = transition_skill_status(
            self.student.id, self.docker.id, trigger_evidence=cert
        )
        self.assertTrue(res["changed"])
        self.assertEqual(res["previous_status"], "evidence_backed")
        self.assertEqual(res["new_status"], "fully_verified")

        summary = get_student_dashboard_summary(self.student.id)
        self.assertEqual(summary["verified_count"], 1)
        self.assertEqual(summary["counts"]["fully_verified"], 1)


if __name__ == "__main__":
    unittest.main()
