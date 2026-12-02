"""Tool definitions and Per-Agent Role-Based Access Control (RBAC) gateway."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, List

from agentforge.integrations.adapters import IntegrationGateway
from agentforge.models import ToolCall, ToolResult
from agentforge.observability.tracer import SpanTimer, Tracer
from agentforge.sandbox.runner import SandboxWorkspace


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: Dict[str, Any]
    handler: Callable[[Dict[str, Any]], str]

    def to_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


class ToolGateway:
    """Enforces tool allowlists per agent and records tool execution spans."""

    def __init__(self, sandbox: SandboxWorkspace, integrations: IntegrationGateway) -> None:
        self.sandbox = sandbox
        self.integrations = integrations
        self._tools: Dict[str, ToolDefinition] = self._build_registry()

    def _build_registry(self) -> Dict[str, ToolDefinition]:
        return {
            "list_files": ToolDefinition(
                name="list_files",
                description="List relative file paths inside the isolated sandbox repository.",
                parameters={"type": "object", "properties": {}, "required": []},
                handler=lambda _: json.dumps(self.sandbox.list_files()),
            ),
            "read_file": ToolDefinition(
                name="read_file",
                description="Read file contents inside the sandbox repository.",
                parameters={
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
                handler=lambda args: self.sandbox.read_file(str(args["path"])),
            ),
            "search_code": ToolDefinition(
                name="search_code",
                description="Search keyword occurrences across sandbox repository files.",
                parameters={
                    "type": "object",
                    "properties": {"keyword": {"type": "string"}},
                    "required": ["keyword"],
                },
                handler=lambda args: json.dumps(self.sandbox.search_code(str(args["keyword"]))),
            ),
            "write_file": ToolDefinition(
                name="write_file",
                description="Create or overwrite a file inside the isolated sandbox workspace.",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
                handler=lambda args: self.sandbox.write_file(str(args["path"]), str(args["content"])),
            ),
            "run_tests": ToolDefinition(
                name="run_tests",
                description="Execute allowlisted test commands inside the isolated sandbox.",
                parameters={
                    "type": "object",
                    "properties": {"command": {"type": "string"}},
                    "required": ["command"],
                },
                handler=self._run_tests_handler,
            ),
            "create_pull_request": ToolDefinition(
                name="create_pull_request",
                description="Open a Pull Request via the GitHub integration adapter.",
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "branch": {"type": "string"},
                        "summary": {"type": "string"},
                    },
                    "required": ["title", "branch", "summary"],
                },
                handler=lambda args: json.dumps(
                    self.integrations.create_pull_request(
                        title=str(args["title"]),
                        branch=str(args["branch"]),
                        summary=str(args["summary"]),
                    )
                ),
            ),
            "notify_slack": ToolDefinition(
                name="notify_slack",
                description="Send a deployment or HITL status message to Slack.",
                parameters={
                    "type": "object",
                    "properties": {
                        "channel": {"type": "string"},
                        "message": {"type": "string"},
                    },
                    "required": ["channel", "message"],
                },
                handler=lambda args: json.dumps(
                    self.integrations.notify_slack(
                        channel=str(args["channel"]),
                        message=str(args["message"]),
                    )
                ),
            ),
        }

    def _run_tests_handler(self, args: Dict[str, Any]) -> str:
        res = self.sandbox.run_command(str(args["command"]))
        return json.dumps(
            {
                "ok": res.ok,
                "returncode": res.returncode,
                "mode": res.mode,
                "stdout": res.stdout,
                "stderr": res.stderr,
            },
            ensure_ascii=False,
        )

    def schemas_for(self, allowed_tools: FrozenSet[str]) -> List[Dict[str, Any]]:
        return [t.to_schema() for name, t in self._tools.items() if name in allowed_tools]

    def execute(
        self,
        *,
        call: ToolCall,
        allowed_tools: FrozenSet[str],
        stage: str,
        agent_name: str,
        tracer: Tracer,
    ) -> ToolResult:
        with SpanTimer() as timer:
            if call.name not in allowed_tools:
                msg = f"RBAC policy violation: agent '{agent_name}' is not permitted to invoke tool '{call.name}'"
                tracer.record(
                    stage=stage,
                    agent_name=agent_name,
                    kind="tool",
                    name=call.name,
                    status="blocked",
                    latency_ms=timer.elapsed_ms,
                    metadata={"reason": msg, "arguments": call.arguments},
                )
                return ToolResult(
                    call_id=call.call_id,
                    name=call.name,
                    ok=False,
                    output=msg,
                    blocked_by_policy=True,
                    latency_ms=timer.elapsed_ms,
                )

            tool = self._tools.get(call.name)
            if not tool:
                msg = f"Unknown tool: {call.name}"
                tracer.record(
                    stage=stage,
                    agent_name=agent_name,
                    kind="tool",
                    name=call.name,
                    status="error",
                    latency_ms=timer.elapsed_ms,
                    metadata={"error": msg},
                )
                return ToolResult(call_id=call.call_id, name=call.name, ok=False, output=msg, latency_ms=timer.elapsed_ms)

            try:
                output = tool.handler(call.arguments)
                status = "ok"
                ok = True
            except Exception as exc:
                output = f"Tool error ({type(exc).__name__}): {exc}"
                status = "error"
                ok = False

        tracer.record(
            stage=stage,
            agent_name=agent_name,
            kind="tool",
            name=call.name,
            status=status,
            latency_ms=timer.elapsed_ms,
            metadata={"arguments_keys": list(call.arguments.keys()), "ok": ok},
        )
        return ToolResult(call_id=call.call_id, name=call.name, ok=ok, output=output, latency_ms=timer.elapsed_ms)
