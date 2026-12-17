"""Step 7 tests for winnowing similarity, AI indicators, task polling, and viva."""

import unittest

from app import create_app
from app.auth.services import register_user
from app.config import TestingConfig
from app.evidence.models import Evidence
from app.extensions import db
from app.integrity.services import (
    REFERENCE_SNIPPETS,
    check_ai_style_indicators,
    run_integrity_pipeline,
)
from app.skills.models import Skill, UserSkill
from app.skills.services import seed_skill_ontology


class IntegrityEngineTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        seed_skill_ontology()

        self.student_a, _ = register_user(
            email="student_a@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
        )
        self.student_b, _ = register_user(
            email="student_b@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
        )
        self.python_skill = Skill.query.filter_by(name="Python").one()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _login(self, email: str):
        self.client.post(
            "/login",
            data={"email": email, "password": "StrongPassword123"},
        )

    def test_similarity_against_reference_and_other_student_flags_without_punishment(self):
        # Student A starts as 'tested'
        db.session.add(
            UserSkill(
                user_id=self.student_a.id,
                skill_id=self.python_skill.id,
                status="tested",
            )
        )
        # Student A submits reference-copied code
        ev_ref = Evidence(
            user_id=self.student_a.id,
            skill_id=self.python_skill.id,
            type="github",
            payload={"repo_full_name": "a/tutorial-copy"},
            accepted=True,
        )
        db.session.add(ev_ref)
        db.session.commit()

        self._login("student_a@example.com")
        check_resp = self.client.post(
            f"/api/integrity/check/{ev_ref.id}",
            json={"files": {"app.py": REFERENCE_SNIPPETS["tutorial_flask_crud"]}},
        )
        self.assertEqual(check_resp.status_code, 200)
        check_data = check_resp.get_json()
        task_id = check_data["task_id"]

        poll_resp = self.client.get(f"/api/tasks/{task_id}/status")
        self.assertEqual(poll_resp.status_code, 200)
        poll_data = poll_resp.get_json()
        self.assertEqual(poll_data["state"], "SUCCESS")
        self.assertFalse(poll_data["result"]["accepted"])
        self.assertTrue(poll_data["result"]["flagged"])
        self.assertTrue(poll_data["result"]["retry_allowed"])

        # Status remains unchanged (no punishment)
        us_a = db.session.get(UserSkill, (self.student_a.id, self.python_skill.id))
        self.assertEqual(us_a.status, "tested")

        flags_resp = self.client.get("/api/me/flags")
        self.assertEqual(flags_resp.status_code, 200)
        flags_items = flags_resp.get_json()["items"]
        self.assertEqual(flags_items[0]["flags"][0]["check_type"], "similarity_check")
        self.client.post("/logout")

        # Student B submits unique code, then Student A copies Student B's code
        unique_code = (
            "class LedgerAccumulator:\n"
            "    def __init__(self, rate_limit_window=60):\n"
            "        self.entries = []\n"
            "        self.window = rate_limit_window\n\n"
            "    def record_event(self, skill_key, weight, decayed=1.0):\n"
            "        if weight <= 0:\n"
            "            raise ValueError('weight must be positive')\n"
            "        computed = round(weight * decayed, 3)\n"
            "        self.entries.append((skill_key, computed))\n"
            "        return computed\n"
        )
        ev_b = Evidence(
            user_id=self.student_b.id,
            skill_id=self.python_skill.id,
            type="github",
            payload={"repo_full_name": "b/original-ledger", "files": {"ledger.py": unique_code}},
            accepted=False,
        )
        db.session.add(ev_b)
        db.session.commit()
        res_b = run_integrity_pipeline(ev_b.id)
        self.assertTrue(res_b["accepted"])

        ev_a_copy = Evidence(
            user_id=self.student_a.id,
            skill_id=self.python_skill.id,
            type="github",
            payload={"repo_full_name": "a/copied-ledger", "files": {"main.py": unique_code}},
            accepted=True,
        )
        db.session.add(ev_a_copy)
        db.session.commit()
        res_a_copy = run_integrity_pipeline(ev_a_copy.id)
        self.assertFalse(res_a_copy["accepted"])
        self.assertEqual(res_a_copy["flags"][0]["check_type"], "similarity_check")
        self.assertEqual(
            res_a_copy["flags"][0]["details"]["matched_source"],
            f"student_evidence:{ev_b.id}",
        )

    def test_ai_style_indicator_reports_confidence_never_verdict(self):
        ai_like = "\n".join(
            [
                "# Here is a clean helper function to compute values",
                "# Sure, let's initialize the configuration cleanly",
                "# Below is an example of deterministic processing",
                "# Importantly, this function initializes state safely",
                "def process_records(records):",
                "    # Helper function to normalize input rows",
                "    normalized = [r.strip() for r in records if r]",
                "    # In summary, return the cleaned list output",
                "    return normalized",
            ]
        )
        indicator = check_ai_style_indicators({"helper.py": ai_like})
        self.assertEqual(indicator["check_type"], "ai_style_indicator")
        self.assertFalse(indicator["details"]["is_verdict"])
        self.assertGreaterEqual(indicator["confidence"], 0.72)

    def test_viva_three_questions_and_flip_rejected_to_accepted(self):
        db.session.add(
            UserSkill(
                user_id=self.student_a.id,
                skill_id=self.python_skill.id,
                status="tested",
            )
        )
        student_code = (
            "def compute_gap_score(demand, verified_level):\n"
            "    if demand < 0 or verified_level < 0:\n"
            "        raise ValueError('Inputs must be non-negative')\n"
            "    return round(demand * (1.0 - min(1.0, verified_level)), 4)\n"
        )
        ev = Evidence(
            user_id=self.student_a.id,
            skill_id=self.python_skill.id,
            type="github",
            payload={"repo_full_name": "a/gap-calc", "files": {"gap_calc.py": student_code}},
            accepted=False,
        )
        db.session.add(ev)
        db.session.commit()

        self._login("student_a@example.com")
        viva_resp = self.client.get(f"/api/viva/{ev.id}")
        self.assertEqual(viva_resp.status_code, 200)
        questions = viva_resp.get_json()["questions"]
        self.assertEqual(len(questions), 3)
        self.assertIn("gap_calc.py", questions[0]["question"])
        self.assertIn("compute_gap_score", questions[0]["question"])

        # Short/unanswered viva fails without penalty
        weak_resp = self.client.post(
            f"/api/viva/{ev.id}/answer",
            json={"answers": {"v1": "ok", "v2": "none", "v3": "yes"}},
        ).get_json()
        self.assertFalse(weak_resp["viva_passed"])
        self.assertFalse(weak_resp["accepted"])
        self.assertTrue(weak_resp["retry_allowed"])

        # Substantive answers grounded in student's own code pass and flip accepted=True
        strong_resp = self.client.post(
            f"/api/viva/{ev.id}/answer",
            json={
                "answers": {
                    "v1": (
                        "In gap_calc, compute_gap_score takes demand and verified_level "
                        "and returns demand multiplied by one minus the clamped verified_level."
                    ),
                    "v2": (
                        "We explicitly check if demand or verified_level is negative and "
                        "raise ValueError to handle invalid edge inputs cleanly."
                    ),
                    "v3": (
                        "We structured gap_calc as a pure deterministic function because "
                        "unit tests can verify exact rounded outputs across demand values."
                    ),
                }
            },
        )
        self.assertEqual(strong_resp.status_code, 200)
        strong_data = strong_resp.get_json()
        self.assertTrue(strong_data["viva_passed"])
        self.assertTrue(strong_data["accepted"])
        self.assertEqual(strong_data["status_transition"]["new_status"], "evidence_backed")

        us = db.session.get(UserSkill, (self.student_a.id, self.python_skill.id))
        self.assertEqual(us.status, "evidence_backed")


if __name__ == "__main__":
    unittest.main()
