# AgentForge — Ticket-to-Deploy Multi-Agent SDLC Platform

AgentForge 是一套專為軟體研發團隊設計的 **AI Agent 平台工程與自動化開發流水線（Control Plane）**，實現 **「從 Ticket 到上線（Ticket → Research → Plan → Code ↔ Review → QA → HITL → Deploy）」** 的可控、可觀測、可隔離執行流程。

---

## 核心系統能力

1. **原生 ReAct + Function Calling 引擎（零 Agent 框架依賴）**
   - 直接透過原生 HTTP Function Calling (`tool_use` / `tool_calls`) 與 Bounded ReAct 迴圈實作（[client.py](src/agentforge/llm/client.py)、[runtime.py](src/agentforge/agents/runtime.py)），不依賴第三方黑盒框架。
   - 支援 **六種執行引擎**：`mock`（離線 Replay + 真實 Sandbox）、`gemini_api`（Google Gemini REST API，原生 Function Calling）、`gemini_cli`（本機 `gemini -p`）、`claude_cli`（本機 `claude -p`）、`anthropic`（Claude Messages API）、`openai`（Chat Completions API）。
2. **6 個 SDLC Agent 角色與最小權限 RBAC**
   - `ResearchAgent` → `PlannerAgent` → `CoderAgent` ↔ `ReviewerAgent` → `QAAgent` → `DeployerAgent`（[roles.py](src/agentforge/agents/roles.py)）。
   - 每個 Agent 綁定工具白名單（[tools.py](src/agentforge/agents/tools.py)）與強制 JSON I/O Contract；越權呼叫立即阻擋並寫入 `blocked` Trace Span。
3. **Blackboard 共享狀態層與任務生命週期**
   - 所有階段產物寫入版本化 Blackboard（[store.py](src/agentforge/state/store.py)），支援 `PENDING` / `RUNNING` / `RETRYING` / `WAITING_APPROVAL` / `COMPLETED` / `FAILED` / `REJECTED` 狀態轉換與 Checkpointing。
   - `ReviewerAgent` 退回修改意見時，Orchestrator 自動觸發 `CoderAgent` 修正重試。
4. **執行環境隔離（Sandbox）與 Human-in-the-Loop（HITL）**
   - 每筆 Run 配置獨立工作區副本，阻擋 Path Traversal 與危險 Shell 指令（[runner.py](src/agentforge/sandbox/runner.py)），並支援 Docker `--network=none --cap-drop=ALL` 容器隔離。
   - 通過 QA 後暫停於 HITL Gate，待人工核准後才由 `DeployerAgent` 開立 PR 與發送 Slack 通知。
5. **可觀測性與自動化 Eval Harness**
   - 結構化 JSON Logs、Span Waterfall、Token 與成本（USD）追蹤（[tracer.py](src/agentforge/observability/tracer.py)）。
   - 內建 Eval Harness（[harness.py](src/agentforge/evals/harness.py)）驗證端到端交付率、Review 自癒能力與 RBAC / Sandbox 安全邊界。

---

## 快速啟動

```bash
# 1. 啟動 Web Control Plane (本機零外部套件即可執行)
PYTHONPATH=src python3 -m agentforge.cli serve --host 127.0.0.1 --port 8080
# 開啟瀏覽器造訪 http://127.0.0.1:8080

# 2. 執行自動化測試
PYTHONPATH=src python3 -m unittest discover -s tests -v

# 3. 透過 CLI 執行 Eval Harness 量化評估
PYTHONPATH=src python3 -m agentforge.cli eval
```

### 切換為免費 Gemini API / 本機 CLI / 其他 LLM API 模式
```bash
# 方式 A：使用 Google AI Studio 免費 Gemini API Key（速度最快，支援原生 Function Calling）
export AGENTFORGE_LLM_PROVIDER=gemini_api
export GEMINI_API_KEY=AIza...
PYTHONPATH=src python3 -m agentforge.cli serve

# 方式 B：使用本機 Gemini CLI (`gemini -p`)
export AGENTFORGE_LLM_PROVIDER=gemini_cli
export GEMINI_API_KEY=AIza...
PYTHONPATH=src python3 -m agentforge.cli serve

# 方式 C：使用本機 Claude Code CLI (`claude -p`)
export AGENTFORGE_LLM_PROVIDER=claude_cli
PYTHONPATH=src python3 -m agentforge.cli serve

# 方式 D：使用 Anthropic API Key
export AGENTFORGE_LLM_PROVIDER=anthropic
export ANTHROPIC_API_KEY=sk-ant-...
PYTHONPATH=src python3 -m agentforge.cli serve
```

### Production 容器化部署（FastAPI + PostgreSQL + Redis + Celery Worker）
```bash
cp .env.example .env
docker compose up --build
```

---

## 架構文件與工程筆記

- [系統架構說明](docs/ARCHITECTURE.md)
- [Agentic Systems 工程設計與實務筆記（協作模式、Blackboard vs RAG、防作弊驗證、Eval 與成本優化）](docs/AGENTIC_SYSTEMS_GUIDE.md)
- [AGENTS.md（Docs-as-Code 專案規範）](AGENTS.md)
- [ADR-001：為何自建 ReAct 引擎而不採用現成 Agent 框架](docs/adr/001-no-agent-framework.md)
- [ADR-002：Blackboard 共享狀態與 Human-in-the-Loop 閘道設計](docs/adr/002-blackboard-and-hitl.md)
