"""Command-line interface for running the server, submitting tickets, and running evals."""

from __future__ import annotations

import argparse
import json
import sys

from agentforge.api.handlers import APIController
from agentforge.api.http_server import create_http_server
from agentforge.config import Settings
from agentforge.evals.harness import EvalHarness
from agentforge.models import TicketInput
from agentforge.pipeline.orchestrator import PipelineService


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentforge", description="AgentForge SDLC Platform CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    serve_p = sub.add_parser("serve", help="Start Web Portfolio & Control Plane server")
    serve_p.add_argument("--host", default=None)
    serve_p.add_argument("--port", type=int, default=None)

    run_p = sub.add_parser("run-ticket", help="Run a ticket synchronously through the SDLC pipeline")
    run_p.add_argument("--title", required=True)
    run_p.add_argument("--description", default="")
    run_p.add_argument(
        "--provider",
        default="mock",
        choices=["mock", "gemini_api", "gemini_cli", "claude_cli", "anthropic", "openai"],
    )
    run_p.add_argument("--auto-approve", action="store_true")

    sub.add_parser("eval", help="Execute the Agent Eval Harness suite")

    args = parser.parse_args(argv)
    settings = Settings.from_env()

    if args.command == "serve":
        host = args.host or settings.host
        port = args.port or settings.port
        service = PipelineService(settings=settings, start_local_worker=True)
        controller = APIController(service)
        controller.seed_if_empty()
        server = create_http_server(host, port, controller, settings.web_dir)
        print(f"AgentForge running at http://{host}:{port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            service.shutdown()
        return 0

    if args.command == "run-ticket":
        service = PipelineService(settings=settings, start_local_worker=False)
        run = service.submit_ticket(
            TicketInput(
                ticket_id="CLI-001",
                title=args.title,
                description=args.description or args.title,
                llm_provider=args.provider,
            ),
            wait=True,
        )
        if args.auto_approve and run.status.value == "WAITING_APPROVAL":
            run = service.approve_or_reject(run.run_id, approved=True, note="Auto-approved via CLI", wait=True)
        print(json.dumps(service.get_run_bundle(run.run_id), indent=2, ensure_ascii=False))
        return 0

    if args.command == "eval":
        service = PipelineService(settings=settings, start_local_worker=False)
        report = EvalHarness(settings).run_suite(persist_to_store=service.store)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if report["passed_cases"] == report["total_cases"] else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
