"""Structured logging, distributed tracing spans, and token/cost accounting."""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, Dict, Optional

from agentforge.models import TraceSpan


# Approximate per-1M token pricing (USD) used for budget & cost tracking.
MODEL_PRICING_PER_1M: Dict[str, tuple[float, float]] = {
    "claude-3-7-sonnet-latest": (3.00, 15.00),
    "claude-3-5-sonnet-latest": (3.00, 15.00),
    "gpt-4o": (2.50, 10.00),
    "mock-agent-v1": (1.50, 6.00),
}


def estimate_cost_usd(model: str, tokens_in: int, tokens_out: int) -> float:
    in_rate, out_rate = MODEL_PRICING_PER_1M.get(model, (3.00, 15.00))
    cost = (tokens_in / 1_000_000) * in_rate + (tokens_out / 1_000_000) * out_rate
    return round(cost, 6)


def get_structured_logger(name: str = "agentforge") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


class Tracer:
    """Records trace spans to the StateStore and emits structured JSON logs."""

    def __init__(self, store: Any, trace_id: str, run_id: str) -> None:
        self.store = store
        self.trace_id = trace_id
        self.run_id = run_id
        self.logger = get_structured_logger()

    def record(
        self,
        *,
        stage: str,
        agent_name: str,
        kind: str,
        name: str,
        status: str,
        latency_ms: float,
        tokens_in: int = 0,
        tokens_out: int = 0,
        model: str = "mock-agent-v1",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> TraceSpan:
        cost = estimate_cost_usd(model, tokens_in, tokens_out) if (tokens_in or tokens_out) else 0.0
        span = TraceSpan(
            trace_id=self.trace_id,
            span_id=uuid.uuid4().hex[:12],
            run_id=self.run_id,
            stage=stage,
            agent_name=agent_name,
            kind=kind,
            name=name,
            status=status,
            latency_ms=round(latency_ms, 2),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost,
            metadata=metadata or {},
        )
        self.store.append_span(span)
        log_payload = {
            "event": "trace_span",
            "trace_id": self.trace_id,
            "run_id": self.run_id,
            "stage": stage,
            "agent": agent_name,
            "kind": kind,
            "name": name,
            "status": status,
            "latency_ms": span.latency_ms,
            "tokens": tokens_in + tokens_out,
            "cost_usd": cost,
        }
        self.logger.info(json.dumps(log_payload, ensure_ascii=False))
        return span


class SpanTimer:
    """Context manager helper for measuring latency in milliseconds."""

    def __init__(self) -> None:
        self._start = 0.0
        self.elapsed_ms = 0.0

    def __enter__(self) -> "SpanTimer":
        self._start = time.perf_counter()
        return self

    def __exit__(self, *_: Any) -> None:
        self.elapsed_ms = (time.perf_counter() - self._start) * 1000.0
