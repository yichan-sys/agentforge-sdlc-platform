import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentforge.agents.roles import AGENT_SPECS
from agentforge.agents.runtime import AgentRuntime, AgentSpec
from agentforge.agents.tools import ToolGateway
from agentforge.integrations.adapters import IntegrationGateway
from agentforge.llm.client import ClaudeCLIClient, GeminiAPIClient, GeminiCLIClient
from agentforge.models import LLMResponse, StageName, ToolCall
from agentforge.observability.tracer import Tracer
from agentforge.sandbox.runner import SandboxWorkspace
from agentforge.state.store import SQLiteBlackboardStore


class _SequenceMockLLM:
    model_name = "mock-test"

    def __init__(self, responses):
        self._responses = list(responses)

    def generate(self, **kwargs):
        return self._responses.pop(0)


class TestSecurityAndRuntime(unittest.TestCase):
    def test_rbac_blocks_disallowed_tool(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo_root = Path(__file__).resolve().parents[1] / "sample_repo"
            sandbox = SandboxWorkspace.provision_from_repo(repo_root, tmp_path / "runs", "r1")
            store = SQLiteBlackboardStore(tmp_path / "db.sqlite")
            tracer = Tracer(store, trace_id="tr1", run_id="r1")
            gateway = ToolGateway(sandbox=sandbox, integrations=IntegrationGateway())

            res = gateway.execute(
                call=ToolCall(call_id="1", name="write_file", arguments={"path": "x.py", "content": "1"}),
                allowed_tools=AGENT_SPECS[StageName.RESEARCH].allowed_tools,
                stage="research",
                agent_name="ResearchAgent",
                tracer=tracer,
            )
            self.assertFalse(res.ok)
            self.assertTrue(res.blocked_by_policy)
            spans = store.list_spans("r1")
            self.assertEqual(spans[0].status, "blocked")

    def test_sandbox_blocks_traversal_and_unsafe_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo_root = Path(__file__).resolve().parents[1] / "sample_repo"
            sandbox = SandboxWorkspace.provision_from_repo(repo_root, tmp_path / "runs", "r2")
            with self.assertRaises(PermissionError):
                sandbox.read_file("../outside.txt")
            with self.assertRaises(PermissionError):
                sandbox.write_file("../../evil.py", "boom")

            cmd_res = sandbox.run_command("cat /etc/passwd")
            self.assertFalse(cmd_res.ok)
            self.assertIn("blocked", cmd_res.stderr)

    def test_runtime_recovers_from_invalid_json_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo_root = Path(__file__).resolve().parents[1] / "sample_repo"
            sandbox = SandboxWorkspace.provision_from_repo(repo_root, tmp_path / "runs", "r3")
            store = SQLiteBlackboardStore(tmp_path / "db.sqlite")
            tracer = Tracer(store, trace_id="tr3", run_id="r3")
            gateway = ToolGateway(sandbox=sandbox, integrations=IntegrationGateway())

            llm = _SequenceMockLLM(
                [
                    LLMResponse(content="not valid json", tokens_in=10, tokens_out=5),
                    LLMResponse(content=json.dumps({"ok_key": "value"}), tokens_in=15, tokens_out=10),
                ]
            )
            runtime = AgentRuntime(llm=llm, tool_gateway=gateway)
            spec = AgentSpec(
                stage=StageName.PLANNER,
                name="TestAgent",
                role_summary="test",
                system_prompt="test",
                allowed_tools=frozenset(),
                required_output_keys=frozenset({"ok_key"}),
                max_steps=3,
            )
            result = runtime.run(spec, "do work", tracer)
            self.assertTrue(result.ok)
            self.assertEqual(result.steps_taken, 2)
            self.assertEqual(result.output["ok_key"], "value")

    def test_claude_cli_client_parses_tool_calls_and_errors(self) -> None:
        client = ClaudeCLIClient(cli_bin="claude", model="sonnet")
        tool_envelope = {
            "is_error": False,
            "result": json.dumps({"tool_calls": [{"name": "list_files", "arguments": {}}]}),
            "usage": {"input_tokens": 120, "cache_read_input_tokens": 30, "output_tokens": 45},
            "modelUsage": {"claude-sonnet-4": {}},
        }
        with (
            patch("agentforge.llm.client.shutil.which", return_value="/usr/local/bin/claude"),
            patch(
                "agentforge.llm.client.subprocess.run",
                return_value=subprocess.CompletedProcess(
                    args=["claude"], returncode=0, stdout=json.dumps(tool_envelope), stderr=""
                ),
            ),
        ):
            resp = client.generate(
                agent_name="ResearchAgent",
                system_prompt="Analyze code",
                messages=[{"role": "user", "content": "Inspect repo"}],
                tools=[{"name": "list_files", "description": "List", "parameters": {"type": "object"}}],
            )
            self.assertEqual(len(resp.tool_calls), 1)
            self.assertEqual(resp.tool_calls[0].name, "list_files")
            self.assertEqual(resp.tokens_in, 150)
            self.assertEqual(resp.tokens_out, 45)
            self.assertEqual(resp.model, "claude-sonnet-4")

        err_envelope = {"is_error": True, "result": "Not logged in · Please run /login"}
        with (
            patch("agentforge.llm.client.shutil.which", return_value="/usr/local/bin/claude"),
            patch(
                "agentforge.llm.client.subprocess.run",
                return_value=subprocess.CompletedProcess(
                    args=["claude"], returncode=1, stdout=json.dumps(err_envelope), stderr=""
                ),
            ),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                client.generate(
                    agent_name="ResearchAgent",
                    system_prompt="sys",
                    messages=[{"role": "user", "content": "hi"}],
                    tools=[],
                )
            self.assertIn("claude auth login", str(ctx.exception))

    def test_gemini_cli_client_parses_response_and_errors(self) -> None:
        client = GeminiCLIClient(cli_bin="gemini", model="gemini-2.5-pro")
        ok_envelope = {
            "session_id": "s1",
            "response": json.dumps({"tool_calls": [{"name": "read_file", "arguments": {"path": "booking_service.py"}}]}),
            "stats": {"models": {"gemini-2.5-pro": {"tokens": {"input": 200, "candidates": 40}}}},
        }
        with (
            patch("agentforge.llm.client.shutil.which", return_value="/usr/local/bin/gemini"),
            patch(
                "agentforge.llm.client.subprocess.run",
                return_value=subprocess.CompletedProcess(
                    args=["gemini"], returncode=0, stdout=json.dumps(ok_envelope), stderr=""
                ),
            ),
        ):
            resp = client.generate(
                agent_name="ResearchAgent",
                system_prompt="Analyze code",
                messages=[{"role": "user", "content": "Inspect repo"}],
                tools=[{"name": "read_file", "description": "Read", "parameters": {"type": "object"}}],
            )
            self.assertEqual(len(resp.tool_calls), 1)
            self.assertEqual(resp.tool_calls[0].name, "read_file")
            self.assertEqual(resp.tokens_in, 200)
            self.assertEqual(resp.tokens_out, 40)
            self.assertEqual(resp.model, "gemini-2.5-pro")

        err_envelope = {"error": {"type": "Error", "message": "Please set an Auth method", "code": 41}}
        with (
            patch("agentforge.llm.client.shutil.which", return_value="/usr/local/bin/gemini"),
            patch(
                "agentforge.llm.client.subprocess.run",
                return_value=subprocess.CompletedProcess(
                    args=["gemini"], returncode=0, stdout=json.dumps(err_envelope), stderr=""
                ),
            ),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                client.generate(
                    agent_name="ResearchAgent",
                    system_prompt="sys",
                    messages=[{"role": "user", "content": "hi"}],
                    tools=[],
                )
            self.assertIn("Please set an Auth method", str(ctx.exception))

    def test_gemini_api_client_parses_function_call(self) -> None:
        client = GeminiAPIClient(api_key="test-key", model="gemini-3-flash-preview")
        api_resp = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"functionCall": {"name": "list_files", "args": {}}},
                        ]
                    },
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {"promptTokenCount": 88, "candidatesTokenCount": 14},
        }
        with patch("agentforge.llm.client._post_json", return_value=api_resp):
            resp = client.generate(
                agent_name="ResearchAgent",
                system_prompt="Analyze",
                messages=[{"role": "user", "content": "Inspect"}],
                tools=[{"name": "list_files", "description": "List", "parameters": {"type": "object"}}],
            )
            self.assertEqual(len(resp.tool_calls), 1)
            self.assertEqual(resp.tool_calls[0].name, "list_files")
            self.assertEqual(resp.tokens_in, 88)
            self.assertEqual(resp.tokens_out, 14)
