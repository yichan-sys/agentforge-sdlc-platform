"""SDLC Pipeline Orchestrator: Blackboard coordination, retries, and HITL gates."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from agentforge.agents.roles import AGENT_SPECS
from agentforge.agents.runtime import AgentRuntime
from agentforge.agents.tools import ToolGateway
from agentforge.config import Settings
from agentforge.integrations.adapters import IntegrationGateway
from agentforge.llm.client import create_llm_client
from agentforge.models import PipelineRun, StageName, TaskStatus, TicketInput
from agentforge.observability.tracer import SpanTimer, Tracer
from agentforge.queue.broker import CeleryBroker, LocalQueueBroker, TaskBroker
from agentforge.sandbox.runner import SandboxWorkspace
from agentforge.state.store import StateStore, create_state_store


class PipelineService:
    """Coordinates multi-agent Ticket-to-Deploy runs with Blackboard state & HITL."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        store: Optional[StateStore] = None,
        start_local_worker: bool = True,
    ) -> None:
        self.settings = settings or Settings.from_env()
        self.store = store or create_state_store(self.settings)
        self.runs_root = self.settings.sqlite_path.parent / "runs"
        self.integrations = IntegrationGateway(
            slack_webhook_url=self.settings.slack_webhook_url,
            github_token=self.settings.github_token,
        )
        self._ephemeral_keys: Dict[str, str] = {}
        self.broker: Optional[TaskBroker] = None
        if self.settings.queue_backend == "celery":
            self.broker = CeleryBroker(self.settings.redis_url)
        elif start_local_worker:
            self.broker = LocalQueueBroker(
                run_handler=self.execute_run_sync,
                resume_handler=self.resume_run_sync,
            )

    def shutdown(self) -> None:
        if self.broker:
            self.broker.shutdown()

    def submit_ticket(self, ticket: TicketInput, wait: bool = False, api_key_override: str = "") -> PipelineRun:
        run_id = f"run_{uuid.uuid4().hex[:10]}"
        trace_id = f"tr_{uuid.uuid4().hex[:12]}"
        provider = (ticket.llm_provider or self.settings.llm_provider).lower()
        if api_key_override:
            self._ephemeral_keys[run_id] = api_key_override
        run = PipelineRun(
            run_id=run_id,
            trace_id=trace_id,
            ticket=ticket.to_dict(),
            status=TaskStatus.PENDING,
            current_stage=StageName.RESEARCH.value,
            llm_provider=provider,
        )
        self.store.create_run(run)
        self.store.write_blackboard(
            run_id=run_id,
            key="ticket",
            stage="intake",
            author_agent="TicketIntake",
            payload=ticket.to_dict(),
        )
        if wait or not self.broker:
            self.execute_run_sync(run_id)
            return self.store.get_run(run_id) or run
        self.broker.enqueue_run(run_id)
        return run

    def approve_or_reject(self, run_id: str, approved: bool, note: str = "", wait: bool = False) -> PipelineRun:
        run = self.store.get_run(run_id)
        if not run:
            raise KeyError(f"Run not found: {run_id}")
        if run.status != TaskStatus.WAITING_APPROVAL:
            raise ValueError(f"Run {run_id} is in status {run.status.value}, not WAITING_APPROVAL")
        if wait or not self.broker:
            self.resume_run_sync(run_id, approved=approved, note=note)
            return self.store.get_run(run_id) or run
        self.broker.enqueue_resume(run_id, approved, note)
        return run

    def _build_runtime(self, run: PipelineRun, sandbox: SandboxWorkspace) -> AgentRuntime:
        llm = create_llm_client(
            run.llm_provider,
            self.settings,
            api_key_override=self._ephemeral_keys.get(run.run_id, ""),
        )
        gateway = ToolGateway(sandbox=sandbox, integrations=self.integrations)
        return AgentRuntime(llm=llm, tool_gateway=gateway)

    def _provision_sandbox(self, run_id: str) -> SandboxWorkspace:
        workspace_dir = (self.runs_root / run_id / "workspace").resolve()
        if workspace_dir.exists():
            return SandboxWorkspace(
                workspace_dir=workspace_dir,
                mode=self.settings.sandbox_mode,
                docker_image=self.settings.sandbox_image,
            )
        return SandboxWorkspace.provision_from_repo(
            source_repo=self.settings.sample_repo_dir,
            runs_root=self.runs_root,
            run_id=run_id,
            mode=self.settings.sandbox_mode,
            docker_image=self.settings.sandbox_image,
        )

    def _execute_stage(
        self,
        run: PipelineRun,
        stage: StageName,
        prompt: str,
        runtime: AgentRuntime,
        tracer: Tracer,
    ) -> Dict[str, Any]:
        spec = AGENT_SPECS[stage]
        run.current_stage = stage.value
        run.attempt_counts[stage.value] = run.attempt_counts.get(stage.value, 0) + 1
        self.store.update_run(run)
        tracer.record(
            stage=stage.value,
            agent_name=spec.name,
            kind="stage_start",
            name=f"{stage.value}_started",
            status="ok",
            latency_ms=0.0,
            metadata={"attempt": run.attempt_counts[stage.value]},
        )

        with SpanTimer() as timer:
            result = runtime.run(spec, prompt, tracer)

        run.total_tokens_in += result.tokens_in
        run.total_tokens_out += result.tokens_out
        run.total_cost_usd = round(run.total_cost_usd + result.cost_usd, 6)
        self.store.update_run(run)

        tracer.record(
            stage=stage.value,
            agent_name=spec.name,
            kind="stage",
            name=f"{stage.value}_attempt_{run.attempt_counts[stage.value]}",
            status="ok" if result.ok else "error",
            latency_ms=timer.elapsed_ms,
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            metadata={"summary": result.summary, "steps": result.steps_taken},
        )
        if not result.ok:
            raise RuntimeError(f"Stage {stage.value} failed: {result.error or result.summary}")

        self.store.write_blackboard(
            run_id=run.run_id,
            key=stage.value,
            stage=stage.value,
            author_agent=spec.name,
            payload=result.output,
        )
        return result.output

    def execute_run_sync(self, run_id: str) -> None:
        run = self.store.get_run(run_id)
        if not run:
            raise KeyError(f"Run not found: {run_id}")

        tracer = Tracer(self.store, trace_id=run.trace_id, run_id=run.run_id)
        run.status = TaskStatus.RUNNING
        run.error = None
        self.store.update_run(run)

        try:
            sandbox = self._provision_sandbox(run.run_id)
            runtime = self._build_runtime(run, sandbox)
            ticket_json = json.dumps(run.ticket, ensure_ascii=False)

            research = self._execute_stage(
                run,
                StageName.RESEARCH,
                f"Analyze this ticket and inspect the repo:\n{ticket_json}",
                runtime,
                tracer,
            )
            plan = self._execute_stage(
                run,
                StageName.PLANNER,
                f"Ticket:\n{ticket_json}\n\nResearch findings:\n{json.dumps(research, ensure_ascii=False)}",
                runtime,
                tracer,
            )

            # Coder <-> Reviewer bounded revision loop (max 2 iterations)
            review_feedback = ""
            max_coding_rounds = 2
            for coding_round in range(1, max_coding_rounds + 1):
                coder_prompt = (
                    f"Ticket:\n{ticket_json}\n\nPlan:\n{json.dumps(plan, ensure_ascii=False)}"
                    + (f"\n\nReview_feedback (revision {coding_round}):\n{review_feedback}" if review_feedback else "")
                )
                code_out = self._execute_stage(run, StageName.CODER, coder_prompt, runtime, tracer)

                review_out = self._execute_stage(
                    run,
                    StageName.REVIEWER,
                    (
                        f"attempt={coding_round}\nTicket:\n{ticket_json}\n"
                        f"Coder summary:\n{json.dumps(code_out, ensure_ascii=False)}"
                    ),
                    runtime,
                    tracer,
                )
                if bool(review_out.get("approved")):
                    break

                if coding_round == max_coding_rounds:
                    raise RuntimeError(
                        f"Reviewer rejected after {max_coding_rounds} attempts: {review_out.get('comments')}"
                    )

                run.status = TaskStatus.RETRYING
                self.store.update_run(run)
                review_feedback = json.dumps(review_out.get("comments", []), ensure_ascii=False)
                tracer.record(
                    stage="reviewer",
                    agent_name="Orchestrator",
                    kind="retry",
                    name="coder_revision_triggered",
                    status="ok",
                    latency_ms=0.0,
                    metadata={"round": coding_round, "comments": review_out.get("comments", [])},
                )
                run.status = TaskStatus.RUNNING
                self.store.update_run(run)

            qa_out = self._execute_stage(
                run,
                StageName.QA,
                (
                    f"Workspace files: {sandbox.list_files()}\n"
                    f"Run `python -m unittest discover -s . -v` directly and verify acceptance criteria for ticket:\n{ticket_json}"
                ),
                runtime,
                tracer,
            )
            if not bool(qa_out.get("passed")):
                raise RuntimeError("QAAgent reported failing tests in sandbox")

            # Human-in-the-Loop Gate before DeployerAgent
            run.status = TaskStatus.WAITING_APPROVAL
            run.current_stage = StageName.DEPLOYER.value
            self.store.update_run(run)
            self.integrations.notify_slack(
                "#eng-approvals",
                f"Run {run.run_id} ({run.ticket.get('title')}) passed QA and awaits HITL approval.",
            )
            tracer.record(
                stage="deployer",
                agent_name="HITLGate",
                kind="hitl",
                name="awaiting_human_approval",
                status="waiting",
                latency_ms=0.0,
                metadata={"ticket_id": run.ticket.get("ticket_id")},
            )
        except Exception as exc:
            run.status = TaskStatus.FAILED
            run.error = str(exc)
            self.store.update_run(run)

    def resume_run_sync(self, run_id: str, approved: bool, note: str = "") -> None:
        run = self.store.get_run(run_id)
        if not run:
            raise KeyError(f"Run not found: {run_id}")
        tracer = Tracer(self.store, trace_id=run.trace_id, run_id=run.run_id)
        run.approval_note = note or ("Approved by reviewer" if approved else "Rejected by reviewer")

        if not approved:
            run.status = TaskStatus.REJECTED
            self.store.update_run(run)
            tracer.record(
                stage="deployer",
                agent_name="HITLGate",
                kind="hitl",
                name="human_rejected",
                status="blocked",
                latency_ms=0.0,
                metadata={"note": run.approval_note},
            )
            return

        tracer.record(
            stage="deployer",
            agent_name="HITLGate",
            kind="hitl",
            name="human_approved",
            status="ok",
            latency_ms=0.0,
            metadata={"note": run.approval_note},
        )
        run.status = TaskStatus.RUNNING
        self.store.update_run(run)
        try:
            sandbox = self._provision_sandbox(run.run_id)
            runtime = self._build_runtime(run, sandbox)
            blackboard = {k: v.payload for k, v in self.store.read_blackboard(run.run_id).items()}
            self._execute_stage(
                run,
                StageName.DEPLOYER,
                f"HITL Approved ({run.approval_note}). Publish PR & notify Slack.\nBlackboard:\n{json.dumps(blackboard, ensure_ascii=False)}",
                runtime,
                tracer,
            )
            run.status = TaskStatus.COMPLETED
            self.store.update_run(run)
        except Exception as exc:
            run.status = TaskStatus.FAILED
            run.error = str(exc)
            self.store.update_run(run)

    def get_run_bundle(self, run_id: str) -> Dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise KeyError(f"Run not found: {run_id}")
        blackboard = {k: v.to_dict() for k, v in self.store.read_blackboard(run_id).items()}
        spans = [s.to_dict() for s in self.store.list_spans(run_id)]
        workspace_dir = (self.runs_root / run_id / "workspace").resolve()
        files: List[str] = []
        if workspace_dir.exists():
            files = SandboxWorkspace(workspace_dir).list_files()
        return {
            "run": run.to_dict(),
            "blackboard": blackboard,
            "spans": spans,
            "workspace_files": files,
        }
