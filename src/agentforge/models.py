"""Core domain models, lifecycle states, and I/O contracts for AgentForge."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    RETRYING = "RETRYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    REJECTED = "REJECTED"


class StageName(str, Enum):
    RESEARCH = "research"
    PLANNER = "planner"
    CODER = "coder"
    REVIEWER = "reviewer"
    QA = "qa"
    DEPLOYER = "deployer"


STAGE_ORDER: List[StageName] = [
    StageName.RESEARCH,
    StageName.PLANNER,
    StageName.CODER,
    StageName.REVIEWER,
    StageName.QA,
    StageName.DEPLOYER,
]


@dataclass
class TicketInput:
    ticket_id: str
    title: str
    description: str
    source: str = "jira"
    priority: str = "P1"
    acceptance_criteria: List[str] = field(default_factory=list)
    llm_provider: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ToolCall:
    call_id: str
    name: str
    arguments: Dict[str, Any]


@dataclass
class ToolResult:
    call_id: str
    name: str
    ok: bool
    output: str
    blocked_by_policy: bool = False
    latency_ms: float = 0.0


@dataclass
class LLMResponse:
    content: str
    tool_calls: List[ToolCall] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    model: str = "mock-agent-v1"
    stop_reason: str = "end_turn"


@dataclass
class AgentResult:
    stage: StageName
    agent_name: str
    ok: bool
    output: Dict[str, Any]
    summary: str
    steps_taken: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["stage"] = self.stage.value
        return data


@dataclass
class BlackboardEntry:
    run_id: str
    key: str
    stage: str
    author_agent: str
    version: int
    payload: Dict[str, Any]
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TraceSpan:
    trace_id: str
    span_id: str
    run_id: str
    stage: str
    agent_name: str
    kind: str  # "stage" | "llm" | "tool" | "hitl" | "retry"
    name: str
    status: str  # "ok" | "error" | "blocked" | "waiting"
    latency_ms: float
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PipelineRun:
    run_id: str
    trace_id: str
    ticket: Dict[str, Any]
    status: TaskStatus
    current_stage: str
    llm_provider: str
    attempt_counts: Dict[str, int] = field(default_factory=dict)
    total_tokens_in: int = 0
    total_tokens_out: int = 0
    total_cost_usd: float = 0.0
    error: Optional[str] = None
    approval_note: Optional[str] = None
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        return data
