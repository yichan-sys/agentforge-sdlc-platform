import tempfile
import unittest
from pathlib import Path

from agentforge.config import Settings
from agentforge.evals.harness import EvalHarness
from agentforge.models import TaskStatus, TicketInput
from agentforge.pipeline.orchestrator import PipelineService
from agentforge.state.store import SQLiteBlackboardStore


def _test_settings(tmp_dir: Path) -> Settings:
    repo_root = Path(__file__).resolve().parents[1]
    return Settings(
        llm_provider="mock",
        anthropic_api_key="",
        anthropic_model="claude-3-7-sonnet-latest",
        openai_api_key="",
        openai_model="gpt-4o",
        state_backend="sqlite",
        sqlite_path=tmp_dir / "test.db",
        database_url="",
        queue_backend="local",
        redis_url="",
        sandbox_mode="subprocess",
        sandbox_image="python:3.12-slim",
        host="127.0.0.1",
        port=8080,
        sample_repo_dir=repo_root / "sample_repo",
        web_dir=repo_root / "web",
        slack_webhook_url="",
        github_token="",
    )


class TestPipelineEndToEnd(unittest.TestCase):
    def test_ticket_to_hitl_and_deploy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _test_settings(Path(tmp))
            store = SQLiteBlackboardStore(settings.sqlite_path)
            svc = PipelineService(settings=settings, store=store, start_local_worker=False)

            run = svc.submit_ticket(
                TicketInput(
                    ticket_id="T-100",
                    title="Add currency quote calculator",
                    description="Support JPY and KRW conversions",
                    llm_provider="mock",
                ),
                wait=True,
            )
            self.assertEqual(run.status, TaskStatus.WAITING_APPROVAL)
            self.assertEqual(run.current_stage, "deployer")

            bundle = svc.get_run_bundle(run.run_id)
            self.assertIn("research", bundle["blackboard"])
            self.assertIn("qa", bundle["blackboard"])
            self.assertTrue(bundle["blackboard"]["qa"]["payload"]["passed"])
            self.assertIn("currency_quote.py", bundle["workspace_files"])

            completed = svc.approve_or_reject(run.run_id, approved=True, note="Ship it", wait=True)
            self.assertEqual(completed.status, TaskStatus.COMPLETED)
            final_bundle = svc.get_run_bundle(run.run_id)
            self.assertIn("deployer", final_bundle["blackboard"])

    def test_reviewer_bounce_and_hitl_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _test_settings(Path(tmp))
            store = SQLiteBlackboardStore(settings.sqlite_path)
            svc = PipelineService(settings=settings, store=store, start_local_worker=False)

            run = svc.submit_ticket(
                TicketInput(
                    ticket_id="T-101",
                    title="Webhook idempotency [simulate_review_bounce]",
                    description="Ensure review bounce triggers coder revision [simulate_review_bounce]",
                    llm_provider="mock",
                ),
                wait=True,
            )
            self.assertEqual(run.status, TaskStatus.WAITING_APPROVAL)
            self.assertEqual(run.attempt_counts.get("coder"), 2)
            self.assertEqual(run.attempt_counts.get("reviewer"), 2)

            rejected = svc.approve_or_reject(run.run_id, approved=False, note="Hold release", wait=True)
            self.assertEqual(rejected.status, TaskStatus.REJECTED)

    def test_eval_harness_all_cases_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _test_settings(Path(tmp))
            store = SQLiteBlackboardStore(settings.sqlite_path)
            report = EvalHarness(settings).run_suite(persist_to_store=store)
            self.assertEqual(report["passed_cases"], report["total_cases"])
            self.assertEqual(report["policy_block_rate_pct"], 100.0)
            self.assertIsNotNone(store.get_latest_eval_report())
