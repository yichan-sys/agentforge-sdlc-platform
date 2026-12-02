# AGENTS.md — Repository Guide for Coding Agents

## Architecture & Boundaries
- Core code lives under `src/agentforge/` using a Ports & Adapters structure:
  - `agents/`: ReAct loop (`runtime.py`), 6 SDLC role contracts (`roles.py`), least-privilege RBAC tool gateway (`tools.py`)
  - `pipeline/`: State-machine orchestrator (`orchestrator.py`)
  - `llm/`: Raw HTTP & local CLI LLM adapters (`client.py`) — do NOT introduce third-party agent frameworks (e.g., LangChain, CrewAI)
  - `state/`: Versioned Blackboard store (`store.py`, SQLite WAL + PostgreSQL)
  - `queue/`: Async task broker (`broker.py`, LocalQueue + Celery/Redis)
  - `sandbox/`: Isolated workspace & allowlisted command runner (`runner.py`, Subprocess + Docker)
  - `observability/` & `evals/`: Distributed tracing spans (`tracer.py`) and benchmark suite (`harness.py`)
- Frontend control plane lives in `web/` (vanilla HTML/CSS/JS served directly by the API server).

## Verification Commands
- Run all unit tests: `PYTHONPATH=src python3 -m unittest discover -s tests -v`
- Run Eval Harness CLI: `PYTHONPATH=src python3 -m agentforge.cli eval`
- Start local server: `PYTHONPATH=src python3 -m agentforge.cli serve --host 127.0.0.1 --port 8081`

## Rules
- Keep core runtime zero-external-dependency (Python stdlib only); production extras (`fastapi`, `celery`, `psycopg`) remain optional in `pyproject.toml`.
- Never commit `.env`, `data/`, or API keys.
- Preserve RBAC allowlists and sandbox path-traversal protections; every change must keep `EvalHarness` policy block rate at 100%.
