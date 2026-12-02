"""Framework-agnostic API controller shared by both stdlib HTTPServer and FastAPI."""

from __future__ import annotations

import json
import shutil
import uuid
from typing import Any, Dict, Tuple

from agentforge.agents.roles import AGENT_SPECS
from agentforge.evals.harness import EvalHarness
from agentforge.models import STAGE_ORDER, TicketInput
from agentforge.pipeline.orchestrator import PipelineService
from agentforge.sandbox.runner import SandboxWorkspace


SAMPLE_TICKETS = [
    {
        "ticket_id": "GOGO-401",
        "title": "支援跨國租車結帳多幣別即時換算 (TWD / USD / JPY / KRW)",
        "description": (
            "旅客於日本/韓國取車時需以目標幣別精準計算報價，並拒絕負數金額與未支援幣別輸入。"
        ),
        "source": "jira",
        "priority": "P1",
        "acceptance_criteria": [
            "使用 Decimal ROUND_HALF_UP 精準進位至小數點後兩位",
            "負數金額與未支援幣別需拋出明確 ValueError",
            "通過 Sandbox 單元測試驗證",
        ],
    },
    {
        "ticket_id": "GOGO-402",
        "title": "強化供應商 Webhook 回呼冪等性鎖 [simulate_review_bounce]",
        "description": (
            "高併發重試時需確保相同 event_id 不會重複建單，並示範 Reviewer 退回 Coder 修正的自我修復迴圈 "
            "[simulate_review_bounce]。"
        ),
        "source": "linear",
        "priority": "P0",
        "acceptance_criteria": [
            "Thread-safe lock 保護 event_id 註冊",
            "空 event_id 必須拒絕",
            "觸發 Reviewer -> Coder 自動修正重試並通過 QA",
        ],
    },
]


class APIController:
    """Handles JSON API routing independently of web framework."""

    def __init__(self, service: PipelineService) -> None:
        self.service = service
        self.eval_harness = EvalHarness(service.settings)

    def seed_if_empty(self) -> None:
        if self.service.store.list_runs(limit=1):
            return
        t = SAMPLE_TICKETS[0]
        run = self.service.submit_ticket(
            TicketInput(
                ticket_id=t["ticket_id"],
                title=t["title"],
                description=t["description"],
                source=t["source"],
                priority=t["priority"],
                acceptance_criteria=t["acceptance_criteria"],
                llm_provider="mock",
            ),
            wait=True,
        )
        self.service.approve_or_reject(run.run_id, approved=True, note="Initial demo run approved", wait=True)
        self.eval_harness.run_suite(persist_to_store=self.service.store)

    def handle(
        self, method: str, path: str, query: Dict[str, str], body: Dict[str, Any] | None = None
    ) -> Tuple[int, Dict[str, Any]]:
        payload = body or {}

        if method == "GET" and path == "/api/health":
            s = self.service.settings
            return 200, {
                "status": "ok",
                "llm_provider": s.llm_provider,
                "state_backend": s.state_backend,
                "queue_backend": s.queue_backend,
                "sandbox_mode": s.sandbox_mode,
                "has_gemini_api_key": bool(s.gemini_api_key),
                "has_gemini_cli": bool(shutil.which(s.gemini_cli_bin)),
                "has_claude_cli": bool(shutil.which(s.claude_cli_bin)),
                "has_anthropic_key": bool(s.anthropic_api_key),
                "has_openai_key": bool(s.openai_api_key),
            }

        if method == "GET" and path == "/api/portfolio":
            agents = [
                {
                    "stage": stage.value,
                    "name": AGENT_SPECS[stage].name,
                    "role_summary": AGENT_SPECS[stage].role_summary,
                    "allowed_tools": sorted(AGENT_SPECS[stage].allowed_tools),
                    "required_output_keys": sorted(AGENT_SPECS[stage].required_output_keys),
                    "max_steps": AGENT_SPECS[stage].max_steps,
                    "requires_hitl_before": AGENT_SPECS[stage].requires_hitl_before,
                }
                for stage in STAGE_ORDER
            ]
            return 200, {"agents": agents, "sample_tickets": SAMPLE_TICKETS}

        if method == "GET" and path == "/api/runs":
            runs = [r.to_dict() for r in self.service.store.list_runs(limit=30)]
            return 200, {"runs": runs}

        if method == "POST" and path == "/api/runs":
            title = str(payload.get("title", "")).strip()
            description = str(payload.get("description", "")).strip()
            if not title:
                return 400, {"error": "title is required"}
            ticket = TicketInput(
                ticket_id=str(payload.get("ticket_id") or f"TKT-{uuid.uuid4().hex[:5].upper()}"),
                title=title,
                description=description or title,
                source=str(payload.get("source") or "jira"),
                priority=str(payload.get("priority") or "P1"),
                acceptance_criteria=list(payload.get("acceptance_criteria") or []),
                llm_provider=payload.get("llm_provider"),
            )
            try:
                run = self.service.submit_ticket(
                    ticket,
                    wait=bool(payload.get("sync", False)),
                    api_key_override=str(payload.get("api_key") or "").strip(),
                )
            except ValueError as exc:
                return 400, {"error": str(exc)}
            return 201, {"run": run.to_dict()}

        if method == "GET" and path.startswith("/api/runs/") and path.endswith("/files"):
            run_id = path.split("/")[3]
            rel_path = query.get("path", "")
            if not rel_path:
                return 400, {"error": "path query param is required"}
            workspace_dir = (self.service.runs_root / run_id / "workspace").resolve()
            if not workspace_dir.exists():
                return 404, {"error": "Workspace not found"}
            try:
                content = SandboxWorkspace(workspace_dir).read_file(rel_path)
            except (FileNotFoundError, PermissionError) as exc:
                return 400, {"error": str(exc)}
            return 200, {"path": rel_path, "content": content}

        if method == "POST" and path.startswith("/api/runs/") and path.endswith("/decision"):
            run_id = path.split("/")[3]
            approved = bool(payload.get("approved", False))
            note = str(payload.get("note", ""))
            try:
                run = self.service.approve_or_reject(
                    run_id, approved=approved, note=note, wait=bool(payload.get("sync", False))
                )
            except KeyError as exc:
                return 404, {"error": str(exc)}
            except ValueError as exc:
                return 409, {"error": str(exc)}
            return 200, {"run": run.to_dict()}

        if method == "GET" and path.startswith("/api/runs/"):
            run_id = path.split("/")[3]
            try:
                bundle = self.service.get_run_bundle(run_id)
            except KeyError as exc:
                return 404, {"error": str(exc)}
            return 200, bundle

        if method == "GET" and path == "/api/evals/latest":
            report = self.service.store.get_latest_eval_report()
            return 200, {"report": report}

        if method == "POST" and path == "/api/evals/run":
            report = self.eval_harness.run_suite(persist_to_store=self.service.store)
            return 200, {"report": report}

        return 404, {"error": f"Route not found: {method} {path}"}
