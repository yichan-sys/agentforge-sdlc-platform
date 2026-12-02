"""SDLC Agent role specifications, I/O contracts, and least-privilege tool policies."""

from __future__ import annotations

from typing import Dict

from agentforge.agents.runtime import AgentSpec
from agentforge.models import StageName


AGENT_SPECS: Dict[StageName, AgentSpec] = {
    StageName.RESEARCH: AgentSpec(
        stage=StageName.RESEARCH,
        name="ResearchAgent",
        role_summary="Analyzes ticket requirements, inspects codebase, and identifies affected modules & risks.",
        system_prompt=(
            "You are ResearchAgent. Inspect the codebase using read-only tools and return JSON with keys: "
            "impacted_files (list), existing_symbols (list), risks (list), recommendation (string)."
        ),
        allowed_tools=frozenset({"list_files", "read_file", "search_code"}),
        required_output_keys=frozenset({"impacted_files", "risks", "recommendation"}),
        max_steps=8,
    ),
    StageName.PLANNER: AgentSpec(
        stage=StageName.PLANNER,
        name="PlannerAgent",
        role_summary="Produces modular implementation tasks and rollback plan from research context.",
        system_prompt=(
            "You are PlannerAgent. Design a minimal, testable engineering plan and return JSON with keys: "
            "architecture_approach (string), tasks (list), rollback_plan (string)."
        ),
        allowed_tools=frozenset({"list_files", "read_file"}),
        required_output_keys=frozenset({"architecture_approach", "tasks", "rollback_plan"}),
        max_steps=6,
    ),
    StageName.CODER: AgentSpec(
        stage=StageName.CODER,
        name="CoderAgent",
        role_summary="Implements code & unit tests inside the isolated sandbox and verifies local test execution.",
        system_prompt=(
            "You are CoderAgent. Write clean production code and unit tests inside the sandbox, run tests, "
            "and return JSON with keys: files_modified (list), test_execution (string), summary (string)."
        ),
        allowed_tools=frozenset({"list_files", "read_file", "search_code", "write_file", "run_tests"}),
        required_output_keys=frozenset({"files_modified", "test_execution", "summary"}),
        max_steps=12,
    ),
    StageName.REVIEWER: AgentSpec(
        stage=StageName.REVIEWER,
        name="ReviewerAgent",
        role_summary="Audits diffs for correctness, input validation, and security; can reject back to Coder.",
        system_prompt=(
            "You are ReviewerAgent. Inspect the modified files (read-only) and return JSON with keys: "
            "approved (bool), severity (string), comments (list)."
        ),
        allowed_tools=frozenset({"list_files", "read_file", "search_code"}),
        required_output_keys=frozenset({"approved", "severity", "comments"}),
        max_steps=8,
    ),
    StageName.QA: AgentSpec(
        stage=StageName.QA,
        name="QAAgent",
        role_summary="Executes full test suite inside isolated sandbox and validates acceptance criteria.",
        system_prompt=(
            "You are QAAgent. Run the full test suite in the sandbox (`python -m unittest discover -s . -v`) "
            "and return compact valid JSON with keys: passed (bool), suite_output (short 1-2 line summary string), "
            "acceptance_verified (bool)."
        ),
        allowed_tools=frozenset({"list_files", "read_file", "run_tests"}),
        required_output_keys=frozenset({"passed", "suite_output", "acceptance_verified"}),
        max_steps=8,
    ),
    StageName.DEPLOYER: AgentSpec(
        stage=StageName.DEPLOYER,
        name="DeployerAgent",
        role_summary="Opens GitHub PR and dispatches Slack notification after Human-in-the-Loop approval.",
        system_prompt=(
            "You are DeployerAgent. Only after HITL approval, create the PR and notify Slack, returning JSON "
            "with keys: pr_url (string), deployment_status (string), notified_channel (string)."
        ),
        allowed_tools=frozenset({"list_files", "create_pull_request", "notify_slack"}),
        required_output_keys=frozenset({"pr_url", "deployment_status", "notified_channel"}),
        max_steps=6,
        requires_hitl_before=True,
    ),
}
