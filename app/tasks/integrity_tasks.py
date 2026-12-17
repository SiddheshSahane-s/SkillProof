"""Celery background tasks for the integrity verification pipeline."""

from app.extensions import celery
from app.integrity.services import run_integrity_pipeline

if hasattr(celery, "task"):

    @celery.task(name="integrity.run_integrity_check")
    def run_integrity_check_task(evidence_id: int, files: dict[str, str] | None = None) -> dict:
        """Execute similarity, commit, and AI-style integrity checks asynchronously."""
        return run_integrity_pipeline(evidence_id, files=files)

else:

    def run_integrity_check_task(evidence_id: int, files: dict[str, str] | None = None) -> dict:
        """Synchronous local fallback when Celery is not installed."""
        return run_integrity_pipeline(evidence_id, files=files)
