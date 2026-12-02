"""Core ReAct + Tool-Use Agent Runtime built directly on LLMClient."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List

from agentforge.agents.tools import ToolGateway
from agentforge.llm.client import LLMClient
from agentforge.models import AgentResult, StageName
from agentforge.observability.tracer import SpanTimer, Tracer, estimate_cost_usd


@dataclass(frozen=True)
class AgentSpec:
    stage: StageName
    name: str
    role_summary: str
    system_prompt: str
    allowed_tools: FrozenSet[str]
    required_output_keys: FrozenSet[str]
    max_steps: int = 6
    requires_hitl_before: bool = False


def extract_json_object(raw_text: str) -> Dict[str, Any]:
    """Extracts a JSON object from raw text or fenced markdown JSON blocks."""
    cleaned = raw_text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fenced:
        cleaned = fenced.group(1)
    elif not cleaned.startswith("{"):
        brace_match = re.search(r"(\{.*\})", cleaned, flags=re.DOTALL)
        if brace_match:
            cleaned = brace_match.group(1)
    parsed = json.loads(cleaned, strict=False)
    if not isinstance(parsed, dict):
        raise ValueError("Agent output must be a JSON object")
    return parsed


class AgentRuntime:
    """Executes an AgentSpec via a bounded ReAct thought -> tool_use -> observation loop."""

    def __init__(self, llm: LLMClient, tool_gateway: ToolGateway) -> None:
        self.llm = llm
        self.tool_gateway = tool_gateway

    def run(self, spec: AgentSpec, task_prompt: str, tracer: Tracer) -> AgentResult:
        messages: List[Dict[str, Any]] = [{"role": "user", "content": task_prompt}]
        tool_schemas = self.tool_gateway.schemas_for(spec.allowed_tools)
        total_in = 0
        total_out = 0
        total_cost = 0.0

        for step in range(1, spec.max_steps + 1):
            with SpanTimer() as timer:
                llm_resp = self.llm.generate(
                    agent_name=spec.name,
                    system_prompt=spec.system_prompt,
                    messages=messages,
                    tools=tool_schemas,
                )
            total_in += llm_resp.tokens_in
            total_out += llm_resp.tokens_out
            total_cost += estimate_cost_usd(llm_resp.model, llm_resp.tokens_in, llm_resp.tokens_out)
            tracer.record(
                stage=spec.stage.value,
                agent_name=spec.name,
                kind="llm",
                name=f"step_{step}",
                status="ok",
                latency_ms=timer.elapsed_ms,
                tokens_in=llm_resp.tokens_in,
                tokens_out=llm_resp.tokens_out,
                model=llm_resp.model,
                metadata={"tool_calls": [tc.name for tc in llm_resp.tool_calls]},
            )

            if llm_resp.tool_calls:
                messages.append(
                    {
                        "role": "assistant",
                        "content": llm_resp.content,
                        "tool_calls": [
                            {"call_id": tc.call_id, "name": tc.name, "arguments": tc.arguments}
                            for tc in llm_resp.tool_calls
                        ],
                    }
                )
                for tc in llm_resp.tool_calls:
                    result = self.tool_gateway.execute(
                        call=tc,
                        allowed_tools=spec.allowed_tools,
                        stage=spec.stage.value,
                        agent_name=spec.name,
                        tracer=tracer,
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.call_id,
                            "content": result.output,
                        }
                    )
                if step == spec.max_steps - 1:
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "You have reached the final step. Do NOT call any more tools; "
                                f"return ONLY your final JSON object with keys: {sorted(spec.required_output_keys)}."
                            ),
                        }
                    )
                continue

            try:
                parsed = extract_json_object(llm_resp.content)
                missing = [k for k in sorted(spec.required_output_keys) if k not in parsed]
                if missing:
                    raise ValueError(f"Missing required contract keys: {missing}")
                return AgentResult(
                    stage=spec.stage,
                    agent_name=spec.name,
                    ok=True,
                    output=parsed,
                    summary=str(parsed.get("summary") or parsed.get("recommendation") or f"{spec.name} completed"),
                    steps_taken=step,
                    tokens_in=total_in,
                    tokens_out=total_out,
                    cost_usd=round(total_cost, 6),
                )
            except Exception as exc:
                if step == spec.max_steps:
                    return AgentResult(
                        stage=spec.stage,
                        agent_name=spec.name,
                        ok=False,
                        output={},
                        summary=f"Contract validation failed: {exc}",
                        steps_taken=step,
                        tokens_in=total_in,
                        tokens_out=total_out,
                        cost_usd=round(total_cost, 6),
                        error=str(exc),
                    )
                messages.append({"role": "assistant", "content": llm_resp.content})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your output violated the JSON I/O contract ({exc}). "
                            f"Return ONLY valid JSON containing keys: {sorted(spec.required_output_keys)}."
                        ),
                    }
                )

        return AgentResult(
            stage=spec.stage,
            agent_name=spec.name,
            ok=False,
            output={},
            summary=f"{spec.name} exceeded max_steps={spec.max_steps}",
            steps_taken=spec.max_steps,
            tokens_in=total_in,
            tokens_out=total_out,
            cost_usd=round(total_cost, 6),
            error="max_steps_exceeded",
        )
