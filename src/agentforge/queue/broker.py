"""Async Task Queue abstraction: Local persistent worker queue + Celery/Redis adapter."""

from __future__ import annotations

import queue
import threading
from typing import Any, Callable, Dict, Protocol


class TaskBroker(Protocol):
    def enqueue_run(self, run_id: str) -> None: ...
    def enqueue_resume(self, run_id: str, approved: bool, note: str) -> None: ...
    def shutdown(self) -> None: ...


class LocalQueueBroker:
    """In-process async worker queue simulating Celery task dispatch without external Redis."""

    def __init__(self, run_handler: Callable[[str], None], resume_handler: Callable[[str, bool, str], None]) -> None:
        self._run_handler = run_handler
        self._resume_handler = resume_handler
        self._q: queue.Queue[tuple[str, Dict[str, Any]]] = queue.Queue()
        self._stop = threading.Event()
        self._worker = threading.Thread(target=self._loop, daemon=True, name="agentforge-local-worker")
        self._worker.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                job_type, payload = self._q.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                if job_type == "run":
                    self._run_handler(payload["run_id"])
                elif job_type == "resume":
                    self._resume_handler(payload["run_id"], payload["approved"], payload["note"])
            finally:
                self._q.task_done()

    def enqueue_run(self, run_id: str) -> None:
        self._q.put(("run", {"run_id": run_id}))

    def enqueue_resume(self, run_id: str, approved: bool, note: str) -> None:
        self._q.put(("resume", {"run_id": run_id, "approved": approved, "note": note}))

    def wait_idle(self) -> None:
        self._q.join()

    def shutdown(self) -> None:
        self._stop.set()
        self._worker.join(timeout=2.0)


class CeleryBroker:
    """Production broker dispatching SDLC pipeline tasks to Celery/Redis workers."""

    def __init__(self, redis_url: str) -> None:
        try:
            from celery import Celery  # type: ignore
        except ImportError as exc:
            raise RuntimeError("celery is required when AGENTFORGE_QUEUE_BACKEND=celery") from exc
        self._celery = Celery("agentforge", broker=redis_url, backend=redis_url)

    def enqueue_run(self, run_id: str) -> None:
        self._celery.send_task("agentforge.tasks.execute_pipeline", args=[run_id])

    def enqueue_resume(self, run_id: str, approved: bool, note: str) -> None:
        self._celery.send_task("agentforge.tasks.resume_pipeline", args=[run_id, approved, note])

    def shutdown(self) -> None:
        return None
