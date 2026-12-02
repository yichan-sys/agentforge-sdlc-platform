"""Celery worker application entrypoint for production distributed deployments."""

from __future__ import annotations

from agentforge.config import Settings
from agentforge.pipeline.orchestrator import PipelineService

settings = Settings.from_env()

try:
    from celery import Celery  # type: ignore
except ImportError:
    celery_app = None
else:
    celery_app = Celery("agentforge", broker=settings.redis_url, backend=settings.redis_url)

    @celery_app.task(name="agentforge.tasks.execute_pipeline", bind=True, max_retries=3)
    def execute_pipeline(self, run_id: str) -> str:  # type: ignore[no-untyped-def]
        service = PipelineService(settings=settings, start_local_worker=False)
        service.execute_run_sync(run_id)
        return run_id

    @celery_app.task(name="agentforge.tasks.resume_pipeline", bind=True, max_retries=3)
    def resume_pipeline(self, run_id: str, approved: bool, note: str) -> str:  # type: ignore[no-untyped-def]
        service = PipelineService(settings=settings, start_local_worker=False)
        service.resume_run_sync(run_id, approved=approved, note=note)
        return run_id
