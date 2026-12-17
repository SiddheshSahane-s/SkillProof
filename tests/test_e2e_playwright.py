"""Playwright E2E tests for key browser flows: signup, tab-switch assessment, passport QR."""

import threading
import unittest

from werkzeug.serving import make_server

from app import create_app
from app.config import TestingConfig
from app.extensions import db
from app.skills.models import Skill
from app.skills.services import seed_skill_ontology

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


class _LiveTestServer(threading.Thread):
    def __init__(self, app):
        super().__init__(daemon=True)
        self.server = make_server("127.0.0.1", 0, app)
        self.port = self.server.server_port

    def run(self):
        self.server.serve_forever()

    def stop(self):
        self.server.shutdown()


@unittest.skipIf(sync_playwright is None, "Playwright is not installed in this environment")
class PlaywrightE2EFlowsTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        seed_skill_ontology()
        self.python_id = Skill.query.filter_by(name="Python").one().id

        self.server = _LiveTestServer(self.app)
        self.server.start()
        self.base_url = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_signup_tab_switch_and_passport_verify_flows(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context()
            page = context.new_page()

            # 1. Signup flow
            page.goto(f"{self.base_url}/signup")
            page.fill('input[name="email"]', "e2e_student@example.com")
            page.fill('input[name="password"]', "StrongPassword123")
            page.select_option('select[name="role"]', "student")
            page.select_option('select[name="student_type"]', "independent")
            page.fill('input[name="city_or_state"]', "Pune, Maharashtra")
            page.click('button[type="submit"]')
            page.wait_for_url("**/student/dashboard")
            self.assertIn("Independent learner", page.content())

            # 2. Timed assessment with tab-switch warning -> skip without punishment
            page.goto(f"{self.base_url}/student/test/{self.python_id}")
            page.evaluate(
                "Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });"
                "document.dispatchEvent(new Event('visibilitychange'));"
            )
            page.wait_for_selector("#proctor-warning:not(.hidden)")
            self.assertIn("warning", page.locator("#proctor-warning").inner_text().lower())

            page.evaluate("document.dispatchEvent(new Event('visibilitychange'));")
            page.wait_for_selector("#assessment-result:not(.hidden)")
            self.assertIn("Not accepted", page.locator("#assessment-result").inner_text())

            # 3. Create Skill Passport and open QR public /verify/<token> link
            page.goto(f"{self.base_url}/student/passport")
            page.fill('input[name="job_ref"]', "Data Analyst")
            page.click('button:has-text("Generate Signed Passport")')
            page.wait_for_selector('img[alt*="QR code"]')

            verify_href = page.locator('a:has-text("Open Public Verify Page")').get_attribute("href")
            page.goto(f"{self.base_url}{verify_href}")
            self.assertIn("Live Signature Verified", page.content())

            browser.close()


if __name__ == "__main__":
    unittest.main()
