"""Scripted 8-step end-to-end SkillProof demo."""

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import create_app  # noqa: E402
from app.auth.demo_seed import seed_synthetic_data  # noqa: E402
from app.auth.models import College, User  # noqa: E402
from app.config import TestingConfig  # noqa: E402
from app.evidence.models import Evidence  # noqa: E402
from app.extensions import db  # noqa: E402
from app.integrity.services import REFERENCE_SNIPPETS  # noqa: E402
from app.leaderboard.services import update_leaderboard_preferences  # noqa: E402
from app.passport.models import Passport  # noqa: E402
from app.skills.models import Skill, UserSkill  # noqa: E402


def run_8_step_demo(verbose: bool = True) -> dict:
    """Execute all 8 end-to-end SkillProof demo steps against TestingConfig."""
    app = create_app(TestingConfig)
    client = app.test_client()
    results: dict = {}

    with app.app_context():
        db.create_all()
        seed_summary = seed_synthetic_data()
        python_skill = Skill.query.filter_by(name="Python").one()
        sql_skill = Skill.query.filter_by(name="SQL").one()

        # Demo Step 1: Independent learner signup & college-independent onboarding
        client.post(
            "/signup",
            data={
                "email": "live_demo@skillproof.dev",
                "password": "DemoPassword123!",
                "role": "student",
                "student_type": "independent",
                "college_name": "",
                "city_or_state": "Pune, Maharashtra",
                "username": "live_demo_dev",
            },
        )
        demo_user = User.query.filter_by(email="live_demo@skillproof.dev").one()
        results["step_1_signup"] = {
            "user_id": demo_user.id,
            "synthetic_students_seeded": seed_summary["total_students"],
            "college_independent": True,
        }

        # Demo Step 2: Add Python skill as unverified & pass proctored assessment -> tested
        client.post("/student/skills", data={"skill_id": python_skill.id})
        client.get(f"/student/test/{python_skill.id}")
        assess_res = client.post(
            f"/api/assessments/{python_skill.id}/submit",
            json={
                "mcq_answers": {"q1": 1, "q2": 1, "q3": 1},
                "coding_answer": "def solve(items):\n    return sum(1 for x in items if x > 0)\n",
            },
        ).get_json()
        results["step_2_assessment_pass"] = {
            "accepted": assess_res["accepted"],
            "score": assess_res["score"],
            "new_status": assess_res["status_transition"]["new_status"],
            "points_awarded": assess_res["points_award"]["points"],
        }

        # Demo Step 3: Proctored tab-switch warning then skip (no punishment)
        client.get(f"/student/test/{sql_skill.id}")
        ev1 = client.post(
            f"/api/assessments/{sql_skill.id}/event",
            json={"event_type": "tab_change"},
        ).get_json()
        ev2 = client.post(
            f"/api/assessments/{sql_skill.id}/event",
            json={"event_type": "tab_change"},
        ).get_json()
        skip_res = client.post(
            f"/api/assessments/{sql_skill.id}/submit",
            json={"mcq_answers": {"q1": 1}, "coding_answer": "", "skipped": True},
        ).get_json()
        sql_status = db.session.get(UserSkill, (demo_user.id, sql_skill.id)).status
        results["step_3_tab_switch_no_punishment"] = {
            "first_warning": bool(ev1["warning"]),
            "second_skipped": ev2["should_skip"],
            "accepted": skip_res["accepted"],
            "sql_status_unchanged": sql_status,
        }

        # Demo Step 4: Flagged repo (no penalty) -> 3-question viva flips to accepted
        ev_repo = Evidence(
            user_id=demo_user.id,
            skill_id=python_skill.id,
            type="github",
            payload={
                "repo_full_name": "live-demo/flask-service",
                "files": {"app.py": REFERENCE_SNIPPETS["tutorial_flask_crud"]},
            },
            accepted=False,
        )
        db.session.add(ev_repo)
        db.session.commit()
        flag_check = client.post(f"/api/integrity/check/{ev_repo.id}").get_json()
        viva_qs = client.get(f"/api/viva/{ev_repo.id}").get_json()
        viva_res = client.post(
            f"/api/viva/{ev_repo.id}/answer",
            json={
                "answers": {
                    "v1": "In app.py, items handles GET and POST requests with jsonify and request payloads.",
                    "v2": "We validate empty or invalid JSON inputs and return clean HTTP error codes.",
                    "v3": "We structured app.py cleanly and verify endpoints with automated unit tests.",
                }
            },
        ).get_json()
        results["step_4_integrity_and_viva"] = {
            "initial_flagged": flag_check["result"]["flagged"],
            "viva_questions_count": len(viva_qs["questions"]),
            "viva_passed": viva_res["viva_passed"],
            "accepted_after_viva": viva_res["accepted"],
            "new_status": viva_res["status_transition"]["new_status"],
        }

        # Demo Step 5: Opt-in leaderboard ranking
        update_leaderboard_preferences(
            demo_user.id, opt_in=True, username="live_demo_dev"
        )
        lb_res = client.get("/api/leaderboard?scope=city&location=pune").get_json()
        results["step_5_leaderboard"] = {
            "visible": lb_res["visible"],
            "group_size": lb_res["group_size"],
            "top_entry": lb_res["entries"][0] if lb_res["entries"] else None,
        }

        # Demo Step 6: Deterministic Gap Report & Explanation-Only Assistant
        gap_res = client.get("/api/me/gap?role=Data%20Analyst").get_json()
        assist_res = client.post(
            "/api/assistant/explain",
            json={"role": "Data Analyst", "question": "What should I build next?"},
        ).get_json()
        results["step_6_gap_and_assistant"] = {
            "role_fit_pct": gap_res["role_fit_pct"],
            "gaps_count": len(gap_res["gaps"]),
            "assistant_mode": assist_res["mode"],
            "assistant_quotes_exact_fit": str(gap_res["role_fit_pct"])
            in assist_res["explanation"],
        }

        # Demo Step 7: Signed Skill Passport, live /verify/<token>, and PDF export
        client.post(
            "/student/passport",
            data={"job_ref": "Data Analyst", "hidden_items": ["gaps"]},
        )
        passport = Passport.query.filter_by(user_id=demo_user.id).one()
        client.post("/logout")
        verify_page = client.get(f"/verify/{passport.token}")
        verify_pdf = client.get(f"/verify/{passport.token}/pdf")
        results["step_7_passport"] = {
            "passport_id": passport.id,
            "verify_status": verify_page.status_code,
            "pdf_is_valid": verify_pdf.status_code == 200
            and verify_pdf.data.startswith(b"%PDF-"),
        }

        # Demo Step 8: Recruiter verified matching + consent & College aggregate analytics
        client.post(
            "/login",
            data={
                "email": "recruiter_demo@skillproof.dev",
                "password": "DemoPassword123!",
            },
        )
        rec_search = client.post(
            "/api/recruiter/search",
            json={"requirement_text": "Looking for Python and SQL engineer"},
        ).get_json()
        contact_req = client.post(
            "/api/recruiter/contact",
            json={"student_id": demo_user.id},
        ).get_json()
        client.post("/logout")

        client.post(
            "/login",
            data={"email": "live_demo@skillproof.dev", "password": "DemoPassword123!"},
        )
        client.post(
            f"/api/me/contact-requests/{contact_req['request_id']}/respond",
            json={"decision": "accepted"},
        )
        client.post("/logout")

        client.post(
            "/login",
            data={"email": "admin_demo@xyzcollege.edu", "password": "DemoPassword123!"},
        )
        college = College.query.filter_by(name="XYZ Engineering College").one()
        college_res = client.get(
            f"/api/college/analytics?college_id={college.id}"
        ).get_json()

        results["step_8_recruiter_and_college"] = {
            "recruiter_matches": rec_search["total_matches"],
            "contact_request_status": "accepted",
            "college_visible": college_res["visible"],
            "college_linked_students": college_res["linked_students"],
            "college_avg_verified_points": college_res["kpis"]["avg_verified_points"],
        }

    if verbose:
        print(json.dumps(results, indent=2))
    return results


if __name__ == "__main__":
    run_8_step_demo(verbose=True)
