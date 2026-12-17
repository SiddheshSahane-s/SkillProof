"""Step 4 tests for JD ingestion, ontology mapping, demand, and evaluation."""

import csv
import json
import unittest
from pathlib import Path

from app import create_app
from app.config import TestingConfig
from app.extensions import db
from app.gap_engine.models import Job
from app.gap_engine.services import (
    DEFAULT_JDS_CSV_PATH,
    DEFAULT_LABELLED_JDS_PATH,
    LOW_CONFIDENCE_THRESHOLD,
    compute_skill_demand,
    ensure_skill_embeddings,
    evaluate_extraction_pipeline,
    map_term_to_skill,
    run_jd_pipeline,
)
from app.skills.services import seed_skill_ontology


class JDPipelineTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestingConfig)
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        seed_skill_ontology()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_dataset_sizes_within_spec(self):
        with Path(DEFAULT_JDS_CSV_PATH).open("r", encoding="utf-8", newline="") as f:
            jds = list(csv.DictReader(f))
        self.assertGreaterEqual(len(jds), 100)
        self.assertLessEqual(len(jds), 200)

        labelled = json.loads(Path(DEFAULT_LABELLED_JDS_PATH).read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(labelled), 50)
        self.assertLessEqual(len(labelled), 100)

    def test_alias_and_embedding_mapping_with_low_confidence_flag(self):
        updated = ensure_skill_embeddings()
        self.assertEqual(updated, 50)

        alias_match = map_term_to_skill("postgres")
        self.assertIsNotNone(alias_match)
        self.assertEqual(alias_match["skill_name"], "PostgreSQL")
        self.assertEqual(alias_match["confidence"], 1.0)
        self.assertFalse(alias_match["low_confidence"])
        self.assertEqual(alias_match["match_method"], "alias")

        emb_match = map_term_to_skill("sql queries and reporting")
        self.assertIsNotNone(emb_match)
        self.assertEqual(emb_match["skill_name"], "SQL")
        self.assertEqual(emb_match["match_method"], "embedding")
        self.assertEqual(
            emb_match["low_confidence"],
            emb_match["confidence"] < LOW_CONFIDENCE_THRESHOLD,
        )

    def test_pipeline_ingestion_idempotency_and_role_demand_formula(self):
        first = run_jd_pipeline(use_llm=False)
        self.assertEqual(first["total_jobs"], 150)
        self.assertGreater(first["job_skill_links"], 0)

        second = run_jd_pipeline(use_llm=False)
        self.assertEqual(second["jobs_created"], 0)
        self.assertEqual(second["total_jobs"], 150)

        da_jobs = Job.query.filter_by(title="Data Analyst").count()
        self.assertEqual(da_jobs, 25)

        da_demand = compute_skill_demand("Data Analyst")
        self.assertTrue(len(da_demand) > 0)
        by_name = {item["skill_name"]: item for item in da_demand}
        self.assertIn("SQL", by_name)
        sql_entry = by_name["SQL"]
        self.assertEqual(
            sql_entry["demand"],
            round(sql_entry["jobs_with_skill"] / da_jobs, 4),
        )

        api_resp = self.client.get("/api/jobs/demand?role=Data%20Analyst")
        self.assertEqual(api_resp.status_code, 200)
        payload = api_resp.get_json()
        self.assertEqual(payload["role"], "Data Analyst")
        self.assertEqual(len(payload["skills"]), len(da_demand))

    def test_evaluation_precision_and_recall_on_labelled_jds(self):
        metrics = evaluate_extraction_pipeline(use_llm=False)
        self.assertEqual(metrics["jds_evaluated"], 60)
        self.assertGreaterEqual(metrics["precision"], 0.85)
        self.assertGreaterEqual(metrics["recall"], 0.85)


if __name__ == "__main__":
    unittest.main()
