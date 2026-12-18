"""Step 8 tests for deterministic scoring formulas, caps, ledger, and leaderboards."""

import unittest

from app import create_app
from app.auth.services import register_user
from app.config import TestingConfig
from app.evidence.models import Evidence
from app.extensions import db
from app.leaderboard.services import (
    query_leaderboard,
    rebuild_leaderboards,
    update_leaderboard_preferences,
)
from app.scoring.models import PointsLedger
from app.scoring.services import (
    CATEGORY_CAPS,
    award_points_for_evidence,
    compute_evidence_points,
    get_user_points_summary,
)
from app.skills.models import Skill, UserSkill
from app.skills.services import seed_skill_ontology


class PointsAndLeaderboardTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        seed_skill_ontology()

        self.python_skill = Skill.query.filter_by(name="Python").one()
        self.sql_skill = Skill.query.filter_by(name="SQL").one()
        self.docker_skill = Skill.query.filter_by(name="Docker").one()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_points_formula_determinism_and_integrity_factor(self):
        res_a = compute_evidence_points(
            category="github",
            accepted=True,
            difficulty="hard",
            age_in_days=180.0,
            half_life_days=180.0,
        )
        res_b = compute_evidence_points(
            category="github",
            accepted=True,
            difficulty="hard",
            age_in_days=180.0,
            half_life_days=180.0,
        )
        self.assertEqual(res_a, res_b)
        # 150 * 2.0 * 1.0 * 0.5 = 150.0
        self.assertEqual(res_a["points"], 150.0)

        flagged = compute_evidence_points(
            category="github",
            accepted=False,
            difficulty="hard",
            age_in_days=0.0,
        )
        self.assertEqual(flagged["points"], 0.0)
        self.assertEqual(flagged["factors"]["integrity_factor"], 0.0)

    def test_same_repo_earns_once_and_per_category_caps_and_ledger(self):
        student, _ = register_user(
            email="scorer@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
        )
        db.session.add_all(
            [
                UserSkill(user_id=student.id, skill_id=self.python_skill.id, status="tested"),
                UserSkill(user_id=student.id, skill_id=self.sql_skill.id, status="tested"),
                UserSkill(user_id=student.id, skill_id=self.docker_skill.id, status="tested"),
            ]
        )
        ev_repo_1 = Evidence(
            user_id=student.id,
            skill_id=self.python_skill.id,
            type="github",
            payload={"repo_full_name": "user/awesome-repo"},
            accepted=True,
        )
        ev_repo_dup = Evidence(
            user_id=student.id,
            skill_id=self.docker_skill.id,
            type="github",
            payload={"repo_full_name": "user/awesome-repo"},
            accepted=True,
        )
        db.session.add_all([ev_repo_1, ev_repo_dup])
        db.session.commit()

        first_award = award_points_for_evidence(ev_repo_1.id, difficulty="medium", age_in_days=0.0)
        self.assertTrue(first_award["awarded"])
        self.assertEqual(first_award["points"], 225.0)  # 150 * 1.5

        dup_award = award_points_for_evidence(ev_repo_dup.id, difficulty="medium", age_in_days=0.0)
        self.assertFalse(dup_award["awarded"])
        self.assertEqual(dup_award["points"], 0.0)

        # Test assessment category cap (300.0): 200 + 200 -> capped at 300 total
        ev_a1 = Evidence(
            user_id=student.id,
            skill_id=self.python_skill.id,
            type="assessment",
            payload={"score": 90},
            accepted=True,
        )
        ev_a2 = Evidence(
            user_id=student.id,
            skill_id=self.sql_skill.id,
            type="assessment",
            payload={"score": 95},
            accepted=True,
        )
        db.session.add_all([ev_a1, ev_a2])
        db.session.commit()

        a1 = award_points_for_evidence(ev_a1.id, difficulty="hard", age_in_days=0.0)
        a2 = award_points_for_evidence(ev_a2.id, difficulty="hard", age_in_days=0.0)
        self.assertEqual(a1["points"], 200.0)
        self.assertEqual(a2["points"], 100.0)  # Capped at remaining 100 toward 300 cap
        self.assertTrue(a2["factors"]["capped"])

        summary = get_user_points_summary(student.id)
        self.assertEqual(summary["by_category"]["assessment"], CATEGORY_CAPS["assessment"])
        self.assertEqual(PointsLedger.query.filter_by(user_id=student.id).count(), 3)

    def test_leaderboard_opt_in_verified_only_min_group_size_and_scopes(self):
        students = []
        for idx in range(4):
            u, _ = register_user(
                email=f"lb_{idx}@example.com",
                password="StrongPassword123",
                role="student",
                student_type="independent",
                city_or_state="Pune, Maharashtra",
            )
            students.append(u)

        # Student 0 has ONLY an unverified skill -> must NOT count on leaderboard
        db.session.add(
            UserSkill(user_id=students[0].id, skill_id=self.python_skill.id, status="unverified")
        )
        ev0 = Evidence(
            user_id=students[0].id,
            skill_id=self.python_skill.id,
            type="assessment",
            payload={},
            accepted=True,
        )
        db.session.add(ev0)
        db.session.commit()
        award_points_for_evidence(ev0.id, difficulty="hard", age_in_days=0.0)
        update_leaderboard_preferences(students[0].id, opt_in=True, username="unverified_u")

        # Students 1 and 2 are verified + opted in (only 2 < min_group_size 3 -> hidden!)
        for i, diff in ((1, "medium"), (2, "hard")):
            db.session.add(
                UserSkill(user_id=students[i].id, skill_id=self.python_skill.id, status="tested")
            )
            ev = Evidence(
                user_id=students[i].id,
                skill_id=self.python_skill.id,
                type="assessment",
                payload={},
                accepted=True,
            )
            db.session.add(ev)
            db.session.commit()
            award_points_for_evidence(ev.id, difficulty=diff, age_in_days=0.0)
            update_leaderboard_preferences(
                students[i].id, opt_in=True, username=f"coder_{i}" if i == 1 else ""
            )

        # Student 3 verified but opted OUT -> hidden from leaderboard
        db.session.add(
            UserSkill(user_id=students[3].id, skill_id=self.python_skill.id, status="tested")
        )
        ev3 = Evidence(
            user_id=students[3].id,
            skill_id=self.python_skill.id,
            type="assessment",
            payload={},
            accepted=True,
        )
        db.session.add(ev3)
        db.session.commit()
        award_points_for_evidence(ev3.id, difficulty="hard", age_in_days=0.0)

        rebuild_leaderboards()
        hidden_board = query_leaderboard(scope="global", min_group_size=3)
        self.assertFalse(hidden_board["visible"])
        self.assertEqual(hidden_board["group_size"], 2)

        # Now Student 3 opts in -> group size reaches 3 -> visible!
        update_leaderboard_preferences(students[3].id, opt_in=True, username="coder_3")
        district_board = self.client.get(
            "/api/leaderboard?scope=district&location=Pune"
        ).get_json()
        self.assertTrue(district_board["visible"])
        self.assertEqual(district_board["group_size"], 3)
        names = [e["display_name"] for e in district_board["entries"]]
        self.assertNotIn("unverified_u", names)
        self.assertIn("coder_1", names)
        self.assertIn("coder_3", names)
        # Student 2 kept auto-generated profile username (no anonymous Learner #id)
        self.assertIn(students[2].student_profile.username, names)

        # Pune area filtering works for students with a Pune area set
        u_area, _ = register_user(
            email="kothrud_user@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
            area="Kothrud",
            username="kothrud_dev",
            leaderboard_opt_in=True,
        )
        db.session.add(
            UserSkill(user_id=u_area.id, skill_id=self.python_skill.id, status="tested")
        )
        ev_area = Evidence(
            user_id=u_area.id,
            skill_id=self.python_skill.id,
            type="assessment",
            payload={},
            accepted=True,
        )
        db.session.add(ev_area)
        db.session.commit()
        award_points_for_evidence(ev_area.id, difficulty="hard", age_in_days=0.0)

        area_board = query_leaderboard(scope="area", location_key="Kothrud", min_group_size=1)
        self.assertTrue(area_board["visible"])
        self.assertEqual(area_board["entries"][0]["display_name"], "kothrud_dev")


if __name__ == "__main__":
    unittest.main()
