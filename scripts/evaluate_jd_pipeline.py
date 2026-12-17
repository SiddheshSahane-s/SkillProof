"""Evaluate JD skill extraction and ontology mapping precision/recall."""

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import create_app  # noqa: E402
from app.config import TestingConfig  # noqa: E402
from app.extensions import db  # noqa: E402
from app.gap_engine.services import evaluate_extraction_pipeline  # noqa: E402
from app.skills.services import seed_skill_ontology  # noqa: E402


def main() -> int:
    app = create_app(TestingConfig)
    with app.app_context():
        db.create_all()
        seed_skill_ontology()
        metrics = evaluate_extraction_pipeline(use_llm=False)
    print(json.dumps(metrics, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
