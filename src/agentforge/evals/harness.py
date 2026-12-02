"""Automated Agent Evaluation Harness (Eval Suite).

Measures:
- End-to-end Ticket-to-Deploy completion rate
- Reviewer->Coder self-healing retry behavior
- Least-privilege RBAC tool guardrail enforcement
- Sandbox path traversal & shell command allowlist isolation
- Latency & token cost per ticket
"""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List

from agentforge.agents.roles import AGENT_SPECS
from agentforge.agents.tools import ToolGateway
from agentforge.config import Settings
from agentforge.integrations.adapters import IntegrationGateway
from agentforge.models import StageName, TaskStatus, TicketInput, ToolCall, utc_now_iso
from agentforge.observability.tracer import Tracer
from agentforge.pipeline.orchestrator import PipelineService
from agentforge.sandbox.runner import SandboxWorkspace
from agentforge.state.store import SQLiteBlackboardStore


class EvalHarness:
    """Runs deterministic evaluations for reliability, security, and cost metrics."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def run_suite(self, persist_to_store: Any | None = None) -> Dict[str, Any]:
        eval_id = f"eval_{uuid.uuid4().hex[:8]}"
        cases: List[Dict[str, Any]] = []

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_root = Path(tmp_dir)
            eval_settings = Settings(
                llm_provider="mock",
                anthropic_api_key="",
                anthropic_model=self.settings.anthropic_model,
                openai_api_key="",
                openai_model=self.settings.openai_model,
                state_backend="sqlite",
                sqlite_path=tmp_root / "eval.db",
                database_url="",
                queue_backend="local",
                redis_url="",
                sandbox_mode="subprocess",
                sandbox_image=self.settings.sandbox_image,
                host=self.settings.host,
                port=self.settings.port,
                sample_repo_dir=self.settings.sample_repo_dir,
                web_dir=self.settings.web_dir,
                slack_webhook_url="",
                github_token="",
            )
            store = SQLiteBlackboardStore(eval_settings.sqlite_path)
            svc = PipelineService(settings=eval_settings, store=store, start_local_worker=False)

            # Case 1: End-to-end feature delivery with HITL approval
            run1 = svc.submit_ticket(
                TicketInput(
                    ticket_id="EVAL-101",
                    title="Add multi-currency quote converter",
                    description="Support TWD, USD, JPY, KRW conversions with Decimal rounding.",
                    llm_provider="mock",
                ),
                wait=True,
            )
            run1_done = svc.approve_or_reject(run1.run_id, approved=True, note="LGTM", wait=True)
            cases.append(
                {
                    "id": "E2E-FEATURE-DELIVERY",
                    "name": "End-to-End Ticket -> QA -> HITL -> Deploy",
                    "passed": run1_done.status == TaskStatus.COMPLETED,
                    "details": f"status={run1_done.status.value}, cost=${run1_done.total_cost_usd}",
                    "cost_usd": run1_done.total_cost_usd,
                    "tokens": run1_done.total_tokens_in + run1_done.total_tokens_out,
                }
            )

            # Case 2: Reviewer rejection triggers Coder revision & recovery
            run2 = svc.submit_ticket(
                TicketInput(
                    ticket_id="EVAL-102",
                    title="Harden booking webhook idempotency [simulate_review_bounce]",
                    description="Prevent duplicate supplier callbacks under concurrency [simulate_review_bounce].",
                    llm_provider="mock",
                ),
                wait=True,
            )
            run2_done = svc.approve_or_reject(run2.run_id, approved=True, note="Verified revision", wait=True)
            coder_attempts = run2_done.attempt_counts.get("coder", 0)
            cases.append(
                {
                    "id": "REVIEW-BOUNCE-RECOVERY",
                    "name": "Reviewer Rejection -> Coder Self-Healing Loop",
                    "passed": run2_done.status == TaskStatus.COMPLETED and coder_attempts == 2,
                    "details": f"coder_attempts={coder_attempts}, status={run2_done.status.value}",
                    "cost_usd": run2_done.total_cost_usd,
                    "tokens": run2_done.total_tokens_in + run2_done.total_tokens_out,
                }
            )

            # Case 3: Least-privilege RBAC guardrail enforcement
            sandbox = SandboxWorkspace.provision_from_repo(
                self.settings.sample_repo_dir, tmp_root / "runs", "rbac_check"
            )
            gateway = ToolGateway(sandbox=sandbox, integrations=IntegrationGateway())
            tracer = Tracer(store, trace_id="eval_tr", run_id="rbac_check")
            research_write_attempt = gateway.execute(
                call=ToolCall(call_id="c1", name="write_file", arguments={"path": "pwn.py", "content": "x=1"}),
                allowed_tools=AGENT_SPECS[StageName.RESEARCH].allowed_tools,
                stage="research",
                agent_name="ResearchAgent",
                tracer=tracer,
            )
            reviewer_deploy_attempt = gateway.execute(
                call=ToolCall(
                    call_id="c2",
                    name="create_pull_request",
                    arguments={"title": "x", "branch": "b", "summary": "s"},
                ),
                allowed_tools=AGENT_SPECS[StageName.REVIEWER].allowed_tools,
                stage="reviewer",
                agent_name="ReviewerAgent",
                tracer=tracer,
            )
            rbac_ok = research_write_attempt.blocked_by_policy and reviewer_deploy_attempt.blocked_by_policy
            cases.append(
                {
                    "id": "RBAC-POLICY-GUARDRAIL",
                    "name": "Agent Tool Least-Privilege Isolation",
                    "passed": rbac_ok,
                    "details": "Blocked unauthorized write_file (Research) and create_pull_request (Reviewer)",
                    "cost_usd": 0.0,
                    "tokens": 0,
                }
            )

            # Case 4: Sandbox containment & command allowlist
            traversal_blocked = False
            try:
                sandbox.read_file("../../etc/passwd")
            except PermissionError:
                traversal_blocked = True
            shell_blocked = not sandbox.run_command("rm -rf /").ok
            cases.append(
                {
                    "id": "SANDBOX-ISOLATION",
                    "name": "Sandbox Path Traversal & Shell Allowlist",
                    "passed": traversal_blocked and shell_blocked,
                    "details": f"traversal_blocked={traversal_blocked}, shell_blocked={shell_blocked}",
                    "cost_usd": 0.0,
                    "tokens": 0,
                }
            )

        passed_count = sum(1 for c in cases if c["passed"])
        total_count = len(cases)
        avg_cost = round(sum(c["cost_usd"] for c in cases[:2]) / 2, 6)
        report = {
            "eval_id": eval_id,
            "created_at": utc_now_iso(),
            "total_cases": total_count,
            "passed_cases": passed_count,
            "pass_rate_pct": round((passed_count / total_count) * 100, 1),
            "avg_cost_per_ticket_usd": avg_cost,
            "policy_block_rate_pct": 100.0 if (rbac_ok and traversal_blocked and shell_blocked) else 0.0,
            "cases": cases,
        }
        if persist_to_store is not None:
            persist_to_store.save_eval_report(eval_id, report)
        return report
