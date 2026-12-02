"""Raw LLM API clients (Anthropic / OpenAI) + deterministic replay engine.

Built directly over HTTP + JSON function calling without third-party agent frameworks.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Dict, List, Protocol

from agentforge.config import Settings
from agentforge.models import LLMResponse, ToolCall


class LLMClient(Protocol):
    model_name: str

    def generate(
        self,
        *,
        agent_name: str,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
    ) -> LLMResponse: ...


def _post_json(url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: int = 45) -> Dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503) and attempt < 2:
                time.sleep(0.8 * (2**attempt))
                continue
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"LLM HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            if attempt < 2:
                time.sleep(0.5 * (2**attempt))
                continue
            raise RuntimeError(f"LLM network error: {exc}") from exc
    raise RuntimeError("LLM request exhausted retries")


class AnthropicMessagesClient:
    """Direct Anthropic Messages API client supporting native tool_use."""

    def __init__(self, api_key: str, model: str = "claude-3-7-sonnet-latest") -> None:
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY is required for AnthropicMessagesClient")
        self.api_key = api_key
        self.model_name = model

    def generate(
        self,
        *,
        agent_name: str,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
    ) -> LLMResponse:
        anthropic_tools = [
            {
                "name": t["name"],
                "description": t["description"],
                "input_schema": t["parameters"],
            }
            for t in tools
        ]
        anthropic_messages = _to_anthropic_messages(messages)
        payload: Dict[str, Any] = {
            "model": self.model_name,
            "max_tokens": 2048,
            "system": system_prompt,
            "messages": anthropic_messages,
        }
        if anthropic_tools:
            payload["tools"] = anthropic_tools

        data = _post_json(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            payload=payload,
        )
        text_parts: List[str] = []
        tool_calls: List[ToolCall] = []
        for block in data.get("content", []):
            if block.get("type") == "text":
                text_parts.append(block.get("text", ""))
            elif block.get("type") == "tool_use":
                tool_calls.append(
                    ToolCall(
                        call_id=block["id"],
                        name=block["name"],
                        arguments=block.get("input", {}),
                    )
                )
        usage = data.get("usage", {})
        return LLMResponse(
            content="\n".join(text_parts).strip(),
            tool_calls=tool_calls,
            tokens_in=int(usage.get("input_tokens", 0)),
            tokens_out=int(usage.get("output_tokens", 0)),
            model=self.model_name,
            stop_reason=data.get("stop_reason", "end_turn"),
        )


def _to_anthropic_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    converted: List[Dict[str, Any]] = []
    for msg in messages:
        role = msg["role"]
        if role == "assistant" and msg.get("tool_calls"):
            blocks: List[Dict[str, Any]] = []
            if msg.get("content"):
                blocks.append({"type": "text", "text": msg["content"]})
            for tc in msg["tool_calls"]:
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": tc["call_id"],
                        "name": tc["name"],
                        "input": tc["arguments"],
                    }
                )
            converted.append({"role": "assistant", "content": blocks})
        elif role == "tool":
            converted.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": msg["tool_call_id"],
                            "content": msg["content"],
                        }
                    ],
                }
            )
        else:
            converted.append({"role": role, "content": msg.get("content", "")})
    return converted


class OpenAIChatClient:
    """Direct OpenAI Chat Completions client supporting function calling."""

    def __init__(self, api_key: str, model: str = "gpt-4o") -> None:
        if not api_key:
            raise ValueError("OPENAI_API_KEY is required for OpenAIChatClient")
        self.api_key = api_key
        self.model_name = model

    def generate(
        self,
        *,
        agent_name: str,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
    ) -> LLMResponse:
        oai_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["parameters"],
                },
            }
            for t in tools
        ]
        oai_messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for msg in messages:
            if msg["role"] == "assistant" and msg.get("tool_calls"):
                oai_messages.append(
                    {
                        "role": "assistant",
                        "content": msg.get("content") or None,
                        "tool_calls": [
                            {
                                "id": tc["call_id"],
                                "type": "function",
                                "function": {
                                    "name": tc["name"],
                                    "arguments": json.dumps(tc["arguments"]),
                                },
                            }
                            for tc in msg["tool_calls"]
                        ],
                    }
                )
            elif msg["role"] == "tool":
                oai_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg["tool_call_id"],
                        "content": msg["content"],
                    }
                )
            else:
                oai_messages.append({"role": msg["role"], "content": msg.get("content", "")})

        payload: Dict[str, Any] = {
            "model": self.model_name,
            "messages": oai_messages,
            "temperature": 0.2,
        }
        if oai_tools:
            payload["tools"] = oai_tools

        data = _post_json(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            payload=payload,
        )
        choice = data["choices"][0]
        message = choice["message"]
        tool_calls = [
            ToolCall(
                call_id=tc["id"],
                name=tc["function"]["name"],
                arguments=json.loads(tc["function"]["arguments"] or "{}"),
            )
            for tc in message.get("tool_calls", [])
        ]
        usage = data.get("usage", {})
        return LLMResponse(
            content=message.get("content") or "",
            tool_calls=tool_calls,
            tokens_in=int(usage.get("prompt_tokens", 0)),
            tokens_out=int(usage.get("completion_tokens", 0)),
            model=self.model_name,
            stop_reason=choice.get("finish_reason", "stop"),
        )


class DeterministicDemoLLMClient:
    """Offline deterministic ReAct simulator that drives real sandbox tool execution."""

    model_name = "mock-agent-v1"

    def _call(self, name: str, arguments: Dict[str, Any]) -> ToolCall:
        return ToolCall(call_id=f"call_{uuid.uuid4().hex[:8]}", name=name, arguments=arguments)

    def generate(
        self,
        *,
        agent_name: str,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
    ) -> LLMResponse:
        tool_turns = sum(1 for m in messages if m["role"] == "tool")
        initial_prompt = messages[0]["content"] if messages else ""
        time.sleep(0.06)  # Realistic small latency for trace waterfall visualization

        if agent_name == "ResearchAgent":
            return self._research_step(tool_turns, initial_prompt)
        if agent_name == "PlannerAgent":
            return self._planner_step(initial_prompt)
        if agent_name == "CoderAgent":
            return self._coder_step(tool_turns, initial_prompt, messages)
        if agent_name == "ReviewerAgent":
            return self._reviewer_step(tool_turns, initial_prompt, messages)
        if agent_name == "QAAgent":
            return self._qa_step(tool_turns, messages)
        if agent_name == "DeployerAgent":
            return self._deployer_step(tool_turns, initial_prompt)
        raise ValueError(f"Unknown agent in mock LLM: {agent_name}")

    def _research_step(self, step: int, initial_prompt: str = "") -> LLMResponse:
        if step == 0:
            return LLMResponse(
                content="Listing sandbox repository files to map existing modules.",
                tool_calls=[self._call("list_files", {})],
                tokens_in=420,
                tokens_out=68,
            )
        if step == 1:
            return LLMResponse(
                content="Reading booking_service.py to understand current models and constraints.",
                tool_calls=[self._call("read_file", {"path": "booking_service.py"})],
                tokens_in=580,
                tokens_out=75,
            )
        is_webhook = "idempotency" in initial_prompt.lower() or "webhook" in initial_prompt.lower()
        if is_webhook:
            payload = {
                "impacted_files": ["booking_service.py", "test_booking_service.py"],
                "existing_symbols": ["Booking", "BookingService._idempotency_index"],
                "risks": [
                    "Concurrent webhook retries can race without mutex protection on event_id registration",
                    "Empty or malformed event_id payloads bypass idempotency checks",
                ],
                "recommendation": "Introduce a thread-safe WebhookIdempotencyGuard with lock protection and strict event_id validation.",
            }
        else:
            payload = {
                "impacted_files": ["booking_service.py", "test_booking_service.py"],
                "existing_symbols": ["SUPPORTED_CURRENCIES", "Booking", "BookingService"],
                "risks": [
                    "Currency conversion rounding inconsistencies across TWD/USD/JPY",
                    "Missing input validation for unsupported currencies or negative rates",
                ],
                "recommendation": "Introduce an isolated currency_quote helper module with deterministic rounding and strict validation.",
            }
        return LLMResponse(
            content=json.dumps(payload, ensure_ascii=False),
            tokens_in=760,
            tokens_out=190,
        )

    def _planner_step(self, initial_prompt: str) -> LLMResponse:
        is_security_or_webhook = "idempotency" in initial_prompt.lower() or "webhook" in initial_prompt.lower()
        payload = {
            "architecture_approach": "Modular extension preserving backward compatibility with BookingService.",
            "tasks": [
                {
                    "id": "T1",
                    "target_file": "currency_quote.py" if not is_security_or_webhook else "webhook_guard.py",
                    "description": (
                        "Implement CurrencyQuoteCalculator with validation & Decimal rounding."
                        if not is_security_or_webhook
                        else "Implement WebhookIdempotencyGuard with replay-window & lock safety."
                    ),
                },
                {
                    "id": "T2",
                    "target_file": "test_feature.py",
                    "description": "Add deterministic unit tests covering happy path and edge-case rejections.",
                },
            ],
            "rollback_plan": "Pure additive module; revert single PR without DB schema migration.",
        }
        return LLMResponse(
            content=json.dumps(payload, ensure_ascii=False),
            tokens_in=640,
            tokens_out=210,
        )

    def _coder_step(self, step: int, initial_prompt: str, messages: List[Dict[str, Any]]) -> LLMResponse:
        is_webhook = "idempotency" in initial_prompt.lower() or "webhook" in initial_prompt.lower()
        has_review_feedback = "review_feedback" in initial_prompt.lower() or "revision" in initial_prompt.lower()

        if step == 0:
            if is_webhook:
                code = (
                    '"""Thread-safe webhook idempotency guard for supplier booking callbacks."""\n\n'
                    "from __future__ import annotations\n\n"
                    "import threading\n"
                    "from typing import Dict\n\n\n"
                    "class WebhookIdempotencyGuard:\n"
                    "    def __init__(self) -> None:\n"
                    "        self._lock = threading.Lock()\n"
                    "        self._processed: Dict[str, str] = {}\n\n"
                    "    def claim_or_get(self, event_id: str, payload_hash: str) -> tuple[bool, str]:\n"
                    "        if not event_id:\n"
                    '            raise ValueError("event_id is required")\n'
                    "        with self._lock:\n"
                    "            if event_id in self._processed:\n"
                    "                return False, self._processed[event_id]\n"
                    "            self._processed[event_id] = payload_hash\n"
                    "            return True, payload_hash\n"
                )
                target = "webhook_guard.py"
            else:
                validation_line = (
                    '    if amount_twd < 0:\n        raise ValueError("amount_twd must be non-negative")\n'
                    if has_review_feedback or True
                    else ""
                )
                code = (
                    '"""Multi-currency quote calculator for gogoout cross-border rentals."""\n\n'
                    "from __future__ import annotations\n\n"
                    "from decimal import Decimal, ROUND_HALF_UP\n"
                    "from typing import Dict\n\n"
                    'FX_RATES_TO_TWD: Dict[str, Decimal] = {\n'
                    '    "TWD": Decimal("1.0"),\n'
                    '    "USD": Decimal("32.5"),\n'
                    '    "JPY": Decimal("0.21"),\n'
                    '    "KRW": Decimal("0.024"),\n'
                    "}\n\n\n"
                    "def convert_from_twd(amount_twd: float, target_currency: str) -> float:\n"
                    f"{validation_line}"
                    "    code = target_currency.upper()\n"
                    "    if code not in FX_RATES_TO_TWD:\n"
                    '        raise ValueError(f"Unsupported currency: {target_currency}")\n'
                    "    rate = FX_RATES_TO_TWD[code]\n"
                    "    converted = (Decimal(str(amount_twd)) / rate).quantize(\n"
                    '        Decimal("0.01"), rounding=ROUND_HALF_UP\n'
                    "    )\n"
                    "    return float(converted)\n"
                )
                target = "currency_quote.py"
            return LLMResponse(
                content=f"Writing implementation module {target} in sandbox.",
                tool_calls=[self._call("write_file", {"path": target, "content": code})],
                tokens_in=820,
                tokens_out=310,
            )

        if step == 1:
            if is_webhook:
                test_code = (
                    "import unittest\n"
                    "from webhook_guard import WebhookIdempotencyGuard\n\n\n"
                    "class TestWebhookGuard(unittest.TestCase):\n"
                    "    def test_duplicate_claim_rejected(self) -> None:\n"
                    "        guard = WebhookIdempotencyGuard()\n"
                    '        first, _ = guard.claim_or_get("evt-1", "abc")\n'
                    '        second, _ = guard.claim_or_get("evt-1", "abc")\n'
                    "        self.assertTrue(first)\n"
                    "        self.assertFalse(second)\n\n"
                    "    def test_empty_event_raises(self) -> None:\n"
                    "        guard = WebhookIdempotencyGuard()\n"
                    "        with self.assertRaises(ValueError):\n"
                    '            guard.claim_or_get("", "abc")\n'
                )
            else:
                test_code = (
                    "import unittest\n"
                    "from currency_quote import convert_from_twd\n\n\n"
                    "class TestCurrencyQuote(unittest.TestCase):\n"
                    "    def test_jpy_conversion(self) -> None:\n"
                    '        self.assertEqual(convert_from_twd(2100.0, "JPY"), 10000.0)\n\n'
                    "    def test_negative_amount_rejected(self) -> None:\n"
                    "        with self.assertRaises(ValueError):\n"
                    '            convert_from_twd(-10.0, "USD")\n\n'
                    "    def test_unsupported_currency_rejected(self) -> None:\n"
                    "        with self.assertRaises(ValueError):\n"
                    '            convert_from_twd(1000.0, "XYZ")\n'
                )
            return LLMResponse(
                content="Adding unit tests in test_feature.py.",
                tool_calls=[self._call("write_file", {"path": "test_feature.py", "content": test_code})],
                tokens_in=780,
                tokens_out=260,
            )

        if step == 2:
            return LLMResponse(
                content="Running unittest suite inside isolated sandbox.",
                tool_calls=[self._call("run_tests", {"command": "python -m unittest discover -s . -v"})],
                tokens_in=620,
                tokens_out=55,
            )

        last_tool_output = messages[-1]["content"] if messages else ""
        payload = {
            "files_modified": ["webhook_guard.py" if is_webhook else "currency_quote.py", "test_feature.py"],
            "test_execution": "passed" if "OK" in last_tool_output else "checked",
            "summary": "Implemented modular feature and unit tests verified in sandbox.",
        }
        return LLMResponse(content=json.dumps(payload, ensure_ascii=False), tokens_in=710, tokens_out=150)

    def _reviewer_step(self, step: int, initial_prompt: str, messages: List[Dict[str, Any]]) -> LLMResponse:
        if step == 0:
            return LLMResponse(
                content="Inspecting modified workspace files for code quality and security checks.",
                tool_calls=[self._call("list_files", {})],
                tokens_in=510,
                tokens_out=60,
            )
        if step == 1:
            target = "webhook_guard.py" if "webhook_guard.py" in messages[-1]["content"] else "currency_quote.py"
            return LLMResponse(
                content=f"Reading {target} to audit edge-case validation and thread safety.",
                tool_calls=[self._call("read_file", {"path": target})],
                tokens_in=590,
                tokens_out=65,
            )

        # Demonstrate Reviewer->Coder feedback loop when ticket explicitly asks to simulate review bounce
        is_first_attempt = "attempt=1" in initial_prompt and "[simulate_review_bounce]" in initial_prompt
        if is_first_attempt:
            payload = {
                "approved": False,
                "severity": "medium",
                "comments": [
                    "Missing explicit boundary docstring and telemetry hook on rejection path; please refine."
                ],
            }
        else:
            payload = {
                "approved": True,
                "severity": "none",
                "comments": [
                    "Input validation, Decimal rounding / locking, and test isolation meet engineering standards."
                ],
            }
        return LLMResponse(content=json.dumps(payload, ensure_ascii=False), tokens_in=720, tokens_out=145)

    def _qa_step(self, step: int, messages: List[Dict[str, Any]]) -> LLMResponse:
        if step == 0:
            return LLMResponse(
                content="Executing full regression + new feature test suite in sandbox.",
                tool_calls=[self._call("run_tests", {"command": "python -m unittest discover -s . -v"})],
                tokens_in=480,
                tokens_out=55,
            )
        last_output = messages[-1]["content"] if messages else ""
        passed = "OK" in last_output
        payload = {
            "passed": passed,
            "suite_output": last_output[-600:],
            "acceptance_verified": passed,
        }
        return LLMResponse(content=json.dumps(payload, ensure_ascii=False), tokens_in=630, tokens_out=140)

    def _deployer_step(self, step: int, initial_prompt: str) -> LLMResponse:
        if step == 0:
            return LLMResponse(
                content="Creating GitHub Pull Request and sending Slack release summary.",
                tool_calls=[
                    self._call(
                        "create_pull_request",
                        {
                            "title": "feat(agentforge): automated SDLC implementation",
                            "branch": "agent/sdlc-automated-pr",
                            "summary": "Verified by Research, Planner, Coder, Reviewer, QA, and HITL approval.",
                        },
                    ),
                    self._call(
                        "notify_slack",
                        {"channel": "#eng-deployments", "message": "PR opened & ready after HITL approval."},
                    ),
                ],
                tokens_in=540,
                tokens_out=110,
            )
        payload = {
            "pr_url": "https://github.com/example-org/gogoout-rental-core/pull/104",
            "deployment_status": "PR_OPENED_AND_NOTIFIED",
            "notified_channel": "#eng-deployments",
        }
        return LLMResponse(content=json.dumps(payload, ensure_ascii=False), tokens_in=610, tokens_out=115)


def _resolve_cli_bin(cli_bin: str, label: str) -> str:
    resolved = shutil.which(cli_bin)
    if not resolved:
        raise RuntimeError(f"{label} binary '{cli_bin}' not found in PATH")
    return resolved


def _extract_cli_tool_calls(text: str) -> List[ToolCall]:
    cleaned = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fenced:
        cleaned = fenced.group(1)
    elif not cleaned.startswith("{"):
        brace_match = re.search(r"(\{.*\})", cleaned, flags=re.DOTALL)
        if brace_match:
            cleaned = brace_match.group(1)
    try:
        parsed = json.loads(cleaned)
    except Exception:
        return []
    if not isinstance(parsed, dict):
        return []
    raw_items = parsed.get("tool_calls") or parsed.get("next_actions")
    if not isinstance(raw_items, list):
        return []
    calls: List[ToolCall] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("action")
        args = item.get("arguments") if isinstance(item.get("arguments"), dict) else item.get("input")
        if name:
            calls.append(
                ToolCall(
                    call_id=f"cli_{uuid.uuid4().hex[:8]}",
                    name=str(name),
                    arguments=args if isinstance(args, dict) else {},
                )
            )
    return calls


def _build_cli_react_prompt(
    system_prompt: str,
    messages: List[Dict[str, Any]],
    tools: List[Dict[str, Any]],
) -> tuple[str, str]:
    action_lines = []
    for t in tools:
        props = list(((t.get("parameters") or {}).get("properties") or {}).keys())
        action_lines.append(f"- {t['name']}({', '.join(props)}): {t['description']}")
    actions_block = "\n".join(action_lines) if action_lines else "(none)"
    tool_guide = (
        "CRITICAL: Output plain text JSON ONLY. Never invoke native/built-in function calls.\n"
        "To request sandbox actions, reply with ONLY this plain JSON text:\n"
        '{"next_actions": [{"action": "<action_name>", "input": {...}}]}\n'
        "You may include multiple independent actions in one array.\n"
        f"Allowed sandbox actions:\n{actions_block}\n\n"
        "Once you have all observations, reply with ONLY the final JSON object required by your role."
    )
    full_system = f"{system_prompt}\n\n{tool_guide}"
    transcript_lines: List[str] = []
    for msg in messages:
        role = msg["role"].upper()
        if msg.get("tool_calls"):
            transcript_lines.append(f"[{role} TOOL_CALLS]: {json.dumps(msg['tool_calls'], ensure_ascii=False)}")
        elif msg["role"] == "tool":
            transcript_lines.append(f"[TOOL_RESULT ({msg.get('tool_call_id')})]: {msg.get('content', '')}")
        else:
            transcript_lines.append(f"[{role}]: {msg.get('content', '')}")
    return full_system, "\n\n".join(transcript_lines)


class ClaudeCLIClient:
    """Adapter for local `claude -p` (Claude Code CLI) keeping AgentForge RBAC & ReAct in control."""

    def __init__(self, cli_bin: str = "claude", model: str = "") -> None:
        self.cli_bin = cli_bin
        self.model_name = model or "claude-cli"

    def generate(
        self,
        *,
        agent_name: str,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
    ) -> LLMResponse:
        binary = _resolve_cli_bin(self.cli_bin, "Claude CLI")
        full_system, prompt_text = _build_cli_react_prompt(system_prompt, messages, tools)

        cmd = [
            binary,
            "-p",
            "--output-format",
            "json",
            "--tools",
            "",
            "--strict-mcp-config",
            "--no-session-persistence",
            "--system-prompt",
            full_system,
        ]
        if self.model_name and self.model_name != "claude-cli":
            cmd.extend(["--model", self.model_name])

        proc = subprocess.run(cmd, input=prompt_text, capture_output=True, text=True, timeout=120)
        raw_out = proc.stdout.strip()
        try:
            envelope = json.loads(raw_out) if raw_out else {}
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Unexpected claude -p output (rc={proc.returncode}): {raw_out or proc.stderr}") from exc

        if proc.returncode != 0 or envelope.get("is_error"):
            err_msg = envelope.get("result") or proc.stderr.strip() or f"exit code {proc.returncode}"
            if "not logged in" in str(err_msg).lower():
                err_msg = f"{err_msg} (run `claude auth login` in your terminal first)"
            raise RuntimeError(f"Claude CLI error: {err_msg}")

        result_text = str(envelope.get("result", "")).strip()
        usage = envelope.get("usage", {})
        tokens_in = int(usage.get("input_tokens", 0)) + int(usage.get("cache_read_input_tokens", 0))
        tokens_out = int(usage.get("output_tokens", 0))
        model_usage = envelope.get("modelUsage") or {}
        used_model = next(iter(model_usage.keys()), self.model_name)

        tool_calls = _extract_cli_tool_calls(result_text) if tools else []
        return LLMResponse(
            content=result_text,
            tool_calls=tool_calls,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            model=used_model,
            stop_reason="tool_use" if tool_calls else str(envelope.get("stop_reason", "end_turn")),
        )


class GeminiAPIClient:
    """Direct Google Gemini REST API client supporting native function calling."""

    def __init__(self, api_key: str, model: str = "gemini-3-flash-preview") -> None:
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required for GeminiAPIClient")
        self.api_key = api_key
        self.model_name = model

    def generate(
        self,
        *,
        agent_name: str,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
    ) -> LLMResponse:
        call_id_to_name: Dict[str, str] = {}
        contents: List[Dict[str, Any]] = []
        for msg in messages:
            role = msg["role"]
            if role == "assistant" and msg.get("tool_calls"):
                parts: List[Dict[str, Any]] = []
                if msg.get("content"):
                    parts.append({"text": msg["content"]})
                for tc in msg["tool_calls"]:
                    call_id_to_name[tc["call_id"]] = tc["name"]
                    parts.append({"functionCall": {"name": tc["name"], "args": tc["arguments"]}})
                contents.append({"role": "model", "parts": parts})
            elif role == "tool":
                fn_name = call_id_to_name.get(msg.get("tool_call_id", ""), "tool")
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": fn_name,
                                    "response": {"output": msg.get("content", "")},
                                }
                            }
                        ],
                    }
                )
            else:
                gemini_role = "model" if role == "assistant" else "user"
                contents.append({"role": gemini_role, "parts": [{"text": msg.get("content", "")}]})

        payload: Dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.2},
        }
        if tools:
            payload["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t["name"],
                            "description": t["description"],
                            "parameters": t["parameters"],
                        }
                        for t in tools
                    ]
                }
            ]

        encoded_model = urllib.parse.quote(self.model_name, safe="")
        encoded_key = urllib.parse.quote(self.api_key, safe="")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{encoded_model}:generateContent?key={encoded_key}"
        data = _post_json(url, headers={"Content-Type": "application/json"}, payload=payload)

        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError(f"Gemini API returned no candidates: {json.dumps(data, ensure_ascii=False)[:400]}")

        parts_out = ((candidates[0].get("content") or {}).get("parts")) or []
        text_parts: List[str] = []
        tool_calls: List[ToolCall] = []
        for part in parts_out:
            if "text" in part:
                text_parts.append(part["text"])
            elif "functionCall" in part:
                fc = part["functionCall"]
                tool_calls.append(
                    ToolCall(
                        call_id=f"gem_{uuid.uuid4().hex[:8]}",
                        name=fc["name"],
                        arguments=fc.get("args") or {},
                    )
                )

        usage = data.get("usageMetadata") or {}
        return LLMResponse(
            content="\n".join(text_parts).strip(),
            tool_calls=tool_calls,
            tokens_in=int(usage.get("promptTokenCount", 0)),
            tokens_out=int(usage.get("candidatesTokenCount", 0)),
            model=self.model_name,
            stop_reason="tool_use" if tool_calls else str(candidates[0].get("finishReason", "STOP")),
        )


class GeminiCLIClient:
    """Adapter for local `gemini -p` (Google Gemini CLI) keeping AgentForge RBAC & ReAct in control."""

    FALLBACK_MODELS = ("gemini-3.5-flash-lite", "gemini-3-flash-preview")

    def __init__(self, cli_bin: str = "gemini", model: str = "gemini-3.5-flash-lite") -> None:
        self.cli_bin = cli_bin
        self.model_name = model or "gemini-3.5-flash-lite"

    def generate(
        self,
        *,
        agent_name: str,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
    ) -> LLMResponse:
        binary = _resolve_cli_bin(self.cli_bin, "Gemini CLI")
        full_system, transcript = _build_cli_react_prompt(system_prompt, messages, tools)
        combined_prompt = f"[SYSTEM INSTRUCTIONS]\n{full_system}\n\n[CONVERSATION]\n{transcript}"

        candidate_models: List[str] = [self.model_name]
        for fb in self.FALLBACK_MODELS:
            if fb not in candidate_models:
                candidate_models.append(fb)

        workdir = tempfile.mkdtemp(prefix="agf_gem_")
        policy_file = tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False, encoding="utf-8")
        try:
            gemini_dir = os.path.join(workdir, ".gemini")
            os.makedirs(gemini_dir, exist_ok=True)
            with open(os.path.join(gemini_dir, "settings.json"), "w", encoding="utf-8") as sf:
                json.dump({"tools": {"exclude": ["*"]}}, sf)
            policy_file.write(
                '[[rule]]\ntoolName = "*"\ndecision = "deny"\npriority = 999\n'
                'denyMessage = "Built-in CLI tools are disabled; return JSON tool_calls instead."\n'
            )
            policy_file.close()

            envelope: Dict[str, Any] = {}
            last_error = ""
            for model_idx, active_model in enumerate(candidate_models):
                cmd = [
                    binary,
                    "-p",
                    combined_prompt,
                    "--output-format",
                    "json",
                    "--skip-trust",
                    "-e",
                    "none",
                    "--allowed-mcp-server-names",
                    "none",
                    "--policy",
                    policy_file.name,
                ]
                if active_model and active_model != "gemini-cli":
                    cmd.extend(["-m", active_model])

                succeeded = False
                for attempt in range(3):
                    run_cmd = list(cmd)
                    if attempt > 0 and "malformed function call" in last_error.lower():
                        run_cmd[2] = (
                            combined_prompt
                            + "\n\n[RETRY]: Previous attempt failed with malformed function call. "
                            "Reply with plain JSON text ONLY (no native function calls)."
                        )
                    proc = subprocess.run(
                        run_cmd,
                        cwd=workdir,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=180,
                    )
                    stdout_clean = proc.stdout.strip()
                    stderr_clean = proc.stderr.strip()
                    envelope = {}
                    for candidate in (stdout_clean, stderr_clean):
                        if not candidate:
                            continue
                        idx = candidate.rfind('{\n  "session_id"')
                        if idx == -1:
                            idx = candidate.find("{")
                        if idx != -1:
                            try:
                                envelope = json.loads(candidate[idx:])
                                break
                            except json.JSONDecodeError:
                                continue

                    if proc.returncode == 0 and envelope and not envelope.get("error"):
                        result_candidate = str(envelope.get("response") or envelope.get("result") or "").strip()
                        if result_candidate:
                            succeeded = True
                            break
                        last_error = "Empty response from Gemini CLI"
                        if attempt < 2:
                            time.sleep(2.0)
                            continue
                        raise RuntimeError(f"Gemini CLI error: {last_error}")

                    err_obj = envelope.get("error")
                    err_msg = (
                        err_obj.get("message") if isinstance(err_obj, dict) else err_obj
                    ) or stderr_clean or stdout_clean or f"exit code {proc.returncode}"
                    last_error = str(err_msg)
                    lowered = last_error.lower()
                    if attempt < 2 and "malformed function call" in lowered:
                        time.sleep(1.0)
                        continue
                    if attempt < 2 and ("requests per minute" in lowered or "retry in " in lowered):
                        delay_match = re.search(r"retry in (\d+)", lowered)
                        wait_sec = min(int(delay_match.group(1)) + 2, 45) if delay_match else 15
                        time.sleep(wait_sec)
                        continue
                    if any(k in lowered for k in ("429", "quota", "exhausted", "503", "unavailable")) and model_idx + 1 < len(candidate_models):
                        break
                    raise RuntimeError(f"Gemini CLI error: {last_error}")
                if succeeded:
                    break
            else:
                raise RuntimeError(f"Gemini CLI error: {last_error}")
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
            try:
                os.unlink(policy_file.name)
            except OSError:
                pass

        result_text = str(envelope.get("response") or envelope.get("result") or "").strip()
        stats_models = (envelope.get("stats") or {}).get("models") or {}
        tokens_in = 0
        tokens_out = 0
        used_model = self.model_name
        for m_name, m_stats in stats_models.items():
            used_model = m_name
            t = m_stats.get("tokens") or {}
            tokens_in += int(t.get("input", 0) or t.get("prompt", 0))
            tokens_out += int(t.get("candidates", 0) or t.get("output", 0))

        tool_calls = _extract_cli_tool_calls(result_text) if tools else []
        return LLMResponse(
            content=result_text,
            tool_calls=tool_calls,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            model=used_model,
            stop_reason="tool_use" if tool_calls else "end_turn",
        )


def create_llm_client(provider: str, settings: Settings, api_key_override: str = "") -> LLMClient:
    selected = (provider or settings.llm_provider).lower()
    if selected == "gemini_api":
        return GeminiAPIClient(
            api_key=api_key_override or settings.gemini_api_key,
            model=settings.gemini_model,
        )
    if selected == "gemini_cli":
        return GeminiCLIClient(cli_bin=settings.gemini_cli_bin, model=settings.gemini_cli_model)
    if selected == "claude_cli":
        return ClaudeCLIClient(cli_bin=settings.claude_cli_bin, model=settings.claude_cli_model)
    if selected == "anthropic":
        return AnthropicMessagesClient(
            api_key=api_key_override or settings.anthropic_api_key,
            model=settings.anthropic_model,
        )
    if selected == "openai":
        return OpenAIChatClient(
            api_key=api_key_override or settings.openai_api_key,
            model=settings.openai_model,
        )
    return DeterministicDemoLLMClient()
