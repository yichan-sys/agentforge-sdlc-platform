import tempfile
import unittest
from pathlib import Path

from agentforge.api.handlers import APIController
from agentforge.pipeline.orchestrator import PipelineService
from agentforge.state.store import SQLiteBlackboardStore
from tests.test_pipeline import _test_settings


class TestAPIController(unittest.TestCase):
    def test_api_routes_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _test_settings(Path(tmp))
            store = SQLiteBlackboardStore(settings.sqlite_path)
            svc = PipelineService(settings=settings, store=store, start_local_worker=False)
            ctrl = APIController(svc)

            code, health = ctrl.handle("GET", "/api/health", {})
            self.assertEqual(code, 200)
            self.assertEqual(health["status"], "ok")

            code, created = ctrl.handle(
                "POST",
                "/api/runs",
                {},
                {"title": "Support EUR currency", "description": "Add EUR rate", "sync": True},
            )
            self.assertEqual(code, 201)
            run_id = created["run"]["run_id"]
            self.assertEqual(created["run"]["status"], "WAITING_APPROVAL")

            code, decided = ctrl.handle(
                "POST",
                f"/api/runs/{run_id}/decision",
                {},
                {"approved": True, "note": "Approved", "sync": True},
            )
            self.assertEqual(code, 200)
            self.assertEqual(decided["run"]["status"], "COMPLETED")

            code, file_data = ctrl.handle("GET", f"/api/runs/{run_id}/files", {"path": "currency_quote.py"})
            self.assertEqual(code, 200)
            self.assertIn("convert_from_twd", file_data["content"])

            code, eval_data = ctrl.handle("POST", "/api/evals/run", {}, {})
            self.assertEqual(code, 200)
            self.assertEqual(eval_data["report"]["pass_rate_pct"], 100.0)
