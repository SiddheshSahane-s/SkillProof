"""Step 12 tests for synthetic cohort seeding and the 8-step end-to-end demo."""

import json
import unittest
from pathlib import Path

from app import create_app
from app.analytics.services import get_college_aggregate_analytics
from app.auth.demo_seed import DEFAULT_SYNTHETIC_PATH, seed_synthetic_data
from app.auth.models import StudentProfile, User
from app.config import TestingConfig
from app.extensions import db
from app.integrity.models import IntegrityFlag
from scripts.run_demo import run_8_step_demo


class SyntheticAndDemoTests(unittest.TestCase):
    def test_synthetic_dataset_composition(self):
        data = json.loads(Path(DEFAULT_SYNTHETIC_PATH).read_text(encoding="utf-8"))
        students = data["students"]
        self.assertGreaterEqual(len(students), 50)
        self.assertLessEqual(len(students), 100)

        kinds = {s["profile_kind"] for s in students}
        self.assertEqual(kinds, {"genuine", "copied", "ai_made"})
        indie = [s for s in students if s["account_type"] == "independent"]
        self.assertGreaterEqual(len(indie), 1)
        self.assertIsNone(indie[0]["college_name"])

    def test_seed_synthetic_data_idempotent_and_flags_without_punishment(self):
        app = create_app(TestingConfig)
        with app.app_context():
            db.create_all()
            first = seed_synthetic_data()
            self.assertEqual(first["students_created"], 65)
            self.assertEqual(first["total_students"], 65)
            self.assertGreater(first["flagged_repos_created"], 0)

            second = seed_synthetic_data()
            self.assertEqual(second["students_created"], 0)
            self.assertEqual(second["total_students"], 65)

            sim_flags = IntegrityFlag.query.filter_by(check_type="similarity_check").count()
            ai_flags = IntegrityFlag.query.filter_by(check_type="ai_style_indicator").count()
            self.assertGreater(sim_flags, 0)
            self.assertGreater(ai_flags, 0)

            indie_user = User.query.filter_by(email="indie_demo@skillproof.dev").one()
            indie_prof = db.session.get(StudentProfile, indie_user.id)
            self.assertIsNone(indie_prof.college_id)
            self.assertEqual(indie_prof.location_source, "self_declared")

            analytics = get_college_aggregate_analytics(first["college_id"])
            self.assertTrue(analytics["visible"])
            self.assertEqual(analytics["linked_students"], 64)

            db.session.remove()
            db.drop_all()

    def test_eight_step_demo_script_succeeds(self):
        res = run_8_step_demo(verbose=False)
        self.assertTrue(res["step_1_signup"]["college_independent"])
        self.assertTrue(res["step_2_assessment_pass"]["accepted"])
        self.assertEqual(res["step_2_assessment_pass"]["new_status"], "tested")
        self.assertTrue(res["step_3_tab_switch_no_punishment"]["second_skipped"])
        self.assertEqual(res["step_3_tab_switch_no_punishment"]["sql_status_unchanged"], "unverified")
        self.assertTrue(res["step_4_integrity_and_viva"]["initial_flagged"])
        self.assertTrue(res["step_4_integrity_and_viva"]["accepted_after_viva"])
        self.assertEqual(res["step_4_integrity_and_viva"]["new_status"], "evidence_backed")
        self.assertTrue(res["step_5_leaderboard"]["visible"])
        self.assertTrue(res["step_6_gap_and_assistant"]["assistant_quotes_exact_fit"])
        self.assertEqual(res["step_7_passport"]["verify_status"], 200)
        self.assertTrue(res["step_7_passport"]["pdf_is_valid"])
        self.assertTrue(res["step_8_recruiter_and_college"]["college_visible"])


if __name__ == "__main__":
    unittest.main()
