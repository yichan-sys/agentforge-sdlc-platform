# AgentForge — Ticket-to-Deploy Multi-Agent SDLC Platform

[![CI](https://github.com/yichan-sys/agentforge-sdlc-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/yichan-sys/agentforge-sdlc-platform/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Zero Agent Frameworks](https://img.shields.io/badge/agent%20frameworks-zero%20(native%20Python)-brightgreen)
![Eval Pass Rate](https://img.shields.io/badge/eval%20pass%20rate-100%25%20(4%2F4)-success)
![RBAC Policy Block](https://img.shields.io/badge/RBAC%20%26%20sandbox%20block-100%25-success)

AgentForge 是一套專為軟體研發團隊設計的 **AI Agent 平台工程與自動化開發流水線（Control Plane）**，實現 **「從 Ticket 到上線（Ticket → Research → Plan → Code ↔ Review → QA → HITL → Deploy）」** 的可控、可觀測、可隔離執行流程。

> **免 API Key 即可完整體驗**：核心執行引擎零第三方套件依賴，內建離線確定性 `mock` Replay 模式＋真實 Sandbox 測試（靶機為跨幣別租車預約服務 `sample_repo/booking_service.py`），一行指令即可啟動完整 Web Control Plane 與 Eval Harness。

---

## 30 秒實機畫面導覽

### 1. 6-Stage Pipeline、HITL 核准閘道、Blackboard 與 Sandbox 程式碼檢視
![Runs & HITL Dashboard](docs/images/01-runs-hitl-dashboard.png)

### 2. Distributed Trace Waterfall、Token 成本追蹤與最小權限 RBAC 矩陣
![Distributed Traces & RBAC](docs/images/02-traces-rbac.png)

### 3. 自動化 Eval Harness 量化驗收（Pass Rate 100% / Policy Block Rate 100%）
![Eval Harness Report](docs/images/03-eval-harness.png)

---

## 系統架構（Ports & Adapters）

```mermaid
flowchart TD
    UI["Web Control Plane / REST API / CLI\n(stdlib HTTPServer or FastAPI + Uvicorn)"] --> ORCH["PipelineService Orchestrator\n(Task Lifecycle State Machine & Retries)"]

    subgraph SDLC["6-Agent SDLC Pipeline (JSON I/O Contract)"]
        direction LR
        R["ResearchAgent\n(Read-Only)"] --> P["PlannerAgent\n(Plan & Rollback)"]
        P --> C["CoderAgent\n(Write & Test)"]
        C --> RV["ReviewerAgent\n(Audit / Reject Loop)"]
        RV -- "Rejected (max 2x)" --> C
        RV -- "Approved" --> QA["QAAgent\n(Full Regression)"]
        QA --> HITL{"HITL Gate\nWAITING_APPROVAL"}
        HITL -- "Human Approved" --> D["DeployerAgent\n(PR & Slack)"]
    end

    ORCH --> SDLC
    ORCH --> BB[("Versioned Blackboard\nSQLite WAL / PostgreSQL")]
    ORCH --> Q["Async Task Broker\nLocalQueue / Celery + Redis"]
    SDLC --> RT["AgentRuntime\n(Native Bounded ReAct + Raw HTTP LLM API)"]
    RT --> GW["ToolGateway (Least-Privilege RBAC)"]
    GW --> SB["SandboxWorkspace\n(Path Containment + Allowlist / Docker --network=none)"]
    ORCH --> TR["Tracer & EvalHarness\n(JSON Logs, Span Waterfall, USD Cost)"]
```

---

## CTO 3 分鐘核心程式碼導覽

| 關注面向 | 核心檔案 | 實作重點 |
| :--- | :--- | :--- |
| **原生 ReAct 引擎（零框架）** | [`src/agentforge/agents/runtime.py`](src/agentforge/agents/runtime.py) | Bounded ReAct 迴圈、`max_steps` 控制、JSON I/O Contract 驗證與格式自癒重試 |
| **多後端原生 LLM API** | [`src/agentforge/llm/client.py`](src/agentforge/llm/client.py) | 直接透過 HTTP 呼叫 Anthropic `/v1/messages`、OpenAI `/v1/chat/completions`、Gemini Function Calling，另支援本機 CLI 與離線 `mock` |
| **角色邊界與最小權限 RBAC** | [`src/agentforge/agents/roles.py`](src/agentforge/agents/roles.py) / [`tools.py`](src/agentforge/agents/tools.py) | 6 角色工具白名單與 `required_output_keys` 契約；越權呼叫立即阻擋並寫入 `blocked` 稽核 Span |
| **狀態機、退件自癒與 HITL** | [`src/agentforge/pipeline/orchestrator.py`](src/agentforge/pipeline/orchestrator.py) | `PENDING → RUNNING → RETRYING → WAITING_APPROVAL → COMPLETED`，QA 後釋放 Worker 等候人工核准 |
| **版本化 Blackboard 狀態層** | [`src/agentforge/state/store.py`](src/agentforge/state/store.py) | SQLite WAL / PostgreSQL 雙後端，支援跨 Worker 斷點續跑與版本歷史 |
| **沙盒與 Docker 隔離** | [`src/agentforge/sandbox/runner.py`](src/agentforge/sandbox/runner.py) | 獨立工作區副本、`Path.resolve()` 防 Path Traversal、指令白名單、Docker `--network=none --cap-drop=ALL --memory=256m --cpus=0.5` |
| **可觀測性與 Eval Harness** | [`src/agentforge/observability/tracer.py`](src/agentforge/observability/tracer.py) / [`evals/harness.py`](src/agentforge/evals/harness.py) | 結構化 JSON Logs、Span Waterfall、Token/USD 成本追蹤，4 大評估情境驗證端到端交付、自癒與安全邊界 |
| **Production 部署介面** | [`src/agentforge/api/fastapi_app.py`](src/agentforge/api/fastapi_app.py) / [`docker-compose.yml`](docker-compose.yml) | FastAPI ASGI + Celery/Redis Worker + PostgreSQL 容器化編排 |

---

## 快速啟動（免 API Key 離線試跑）

```bash
# 1. 啟動 Web Control Plane（Python 3.11+ 零外部套件即可執行，預設內建 mock + 真實 Sandbox）
PYTHONPATH=src python3 -m agentforge.cli serve --host 127.0.0.1 --port 8080
# 開啟瀏覽器造訪 http://127.0.0.1:8080

# 2. 執行自動化單元測試（10 項測試）
PYTHONPATH=src python3 -m unittest discover -s tests -v

# 3. 透過 CLI 執行 Eval Harness 量化評估（4/4 情境，Pass Rate 100% / Policy Block 100%）
PYTHONPATH=src python3 -m agentforge.cli eval
```

### 切換為真實 LLM API / 本機 CLI 模式
```bash
# 方式 A：Anthropic Claude API（原生 tool_use）
export AGENTFORGE_LLM_PROVIDER=anthropic
export ANTHROPIC_API_KEY=sk-ant-...
PYTHONPATH=src python3 -m agentforge.cli serve

# 方式 B：Google Gemini API（原生 Function Calling）
export AGENTFORGE_LLM_PROVIDER=gemini_api
export GEMINI_API_KEY=AIza...
PYTHONPATH=src python3 -m agentforge.cli serve

# 方式 C：OpenAI API（Chat Completions tool_calls）
export AGENTFORGE_LLM_PROVIDER=openai
export OPENAI_API_KEY=sk-...
PYTHONPATH=src python3 -m agentforge.cli serve

# 方式 D：本機 CLI（claude -p / gemini -p）
export AGENTFORGE_LLM_PROVIDER=claude_cli   # 或 gemini_cli
PYTHONPATH=src python3 -m agentforge.cli serve
```

### Production 容器化部署（FastAPI + PostgreSQL + Redis + Celery Worker）
```bash
cp .env.example .env
docker compose up --build
```

---

## 架構文件與工程決策紀錄（Docs-as-Code）

- [系統架構說明（含給非工程背景夥伴的白話版 Executive Summary）](docs/ARCHITECTURE.md)
- [Agentic Systems 工程設計與實務筆記（協作模式、Blackboard vs RAG、防球員兼裁判驗證、Eval 與成本優化）](docs/AGENTIC_SYSTEMS_GUIDE.md)
- [AGENTS.md（Docs-as-Code 專案規範）](AGENTS.md)
- [ADR-001：為何自建 ReAct 引擎而不採用現成 Agent 框架](docs/adr/001-no-agent-framework.md)
- [ADR-002：Blackboard 共享狀態與 Human-in-the-Loop 閘道設計](docs/adr/002-blackboard-and-hitl.md)
