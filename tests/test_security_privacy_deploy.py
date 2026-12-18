"""Step 14 tests for security headers, consent, signed URLs, snapshot purge, and limitations."""

import io
import os
import tempfile
import time
import unittest
from pathlib import Path

from app import create_app
from app.auth.services import register_user
from app.config import ProductionConfig, TestingConfig
from app.evidence.services import purge_expired_snapshots
from app.extensions import db
from app.skills.models import Skill
from app.skills.services import seed_skill_ontology


class SecurityPrivacyDeployTests(unittest.TestCase):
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
            email="sec_student@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
        )
        self.other_student, _ = register_user(
            email="other_student@example.com",
            password="StrongPassword123",
            role="student",
            student_type="independent",
        )
        self.python_skill = Skill.query.filter_by(name="Python").one()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self._tmp_instance.cleanup()

    def _login(self, email: str):
        self.client.post(
            "/login",
            data={"email": email, "password": "StrongPassword123"},
        )

    def test_security_headers_and_limitations_page(self):
        resp = self.client.get("/limitations")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"System Limitations", resp.data)
        self.assertIn(b"Synthetic Data", resp.data)
        self.assertIn(b"never verdicts", resp.data)

        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertEqual(
            resp.headers.get("Referrer-Policy"),
            "strict-origin-when-cross-origin",
        )
        self.assertIn("camera=(self)", resp.headers.get("Permissions-Policy", ""))

    def test_consent_screens_present_on_assessment_and_leaderboard(self):
        self._login("sec_student@example.com")
        test_page = self.client.get(f"/student/test/{self.python_skill.id}")
        self.assertEqual(test_page.status_code, 200)
        self.assertIn(b"webcam-consent-checkbox", test_page.data)
        self.assertIn(b"explicit consent", test_page.data)

        profile_page = self.client.get("/student/profile")
        self.assertEqual(profile_page.status_code, 200)
        self.assertIn(b"Show me on public leaderboards", profile_page.data)

    def test_magic_byte_validation_and_signed_upload_access(self):
        self._login("sec_student@example.com")

        # Fake PDF without %PDF- header rejected
        fake_pdf = self.client.post(
            "/api/evidence/certificate",
            data={
                "skill_id": self.python_skill.id,
                "title": "Fake PDF",
                "file": (io.BytesIO(b"MZ_not_a_pdf"), "fake.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(fake_pdf.status_code, 400)

        # Valid TXT certificate uploaded and stored under instance/uploads/<uid>/
        ok_cert = self.client.post(
            "/api/evidence/certificate",
            data={
                "skill_id": self.python_skill.id,
                "title": "Python Certificate",
                "file": (io.BytesIO(b"Verified Python completion"), "cert.txt"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(ok_cert.status_code, 201)
        meta = ok_cert.get_json()["metadata"]
        stored_filename = f"{meta['sha256'][:12]}_{meta['filename']}"

        signed_resp = self.client.post(
            "/api/evidence/signed-upload-url",
            json={"filename": stored_filename, "action": "download"},
        )
        self.assertEqual(signed_resp.status_code, 201)
        signed_data = signed_resp.get_json()

        # Owner can download via signed URL
        dl_resp = self.client.get(signed_data["url"])
        self.assertEqual(dl_resp.status_code, 200)
        self.assertEqual(dl_resp.data, b"Verified Python completion")
        dl_resp.close()

        # Tampered token rejected
        bad_dl = self.client.get(f"/evidence/uploads/{signed_data['token']}tampered")
        self.assertEqual(bad_dl.status_code, 404)

        # Different student forbidden
        self.client.post("/logout")
        self._login("other_student@example.com")
        other_dl = self.client.get(signed_data["url"])
        self.assertEqual(other_dl.status_code, 403)

    def test_snapshot_short_retention_purge(self):
        snap_dir = Path(self.app.instance_path) / "snapshots"
        snap_dir.mkdir(parents=True, exist_ok=True)
        old_file = snap_dir / "old_frame.jpg"
        fresh_file = snap_dir / "fresh_frame.jpg"
        old_file.write_bytes(b"old")
        fresh_file.write_bytes(b"fresh")

        now = time.time()
        os.utime(old_file, (now - 600, now - 600))
        os.utime(fresh_file, (now - 10, now - 10))

        deleted = purge_expired_snapshots(snap_dir, retention_seconds=300, now_ts=now)
        self.assertEqual(deleted, 1)
        self.assertFalse(old_file.exists())
        self.assertTrue(fresh_file.exists())

    def test_production_config_rejects_default_secrets(self):
        with self.assertRaises(RuntimeError):
            ProductionConfig.validate()


if __name__ == "__main__":
    unittest.main()
