# AgentForge 系統架構說明（Architecture Overview）

## 1. 給非工程背景夥伴的白話說明（Executive Summary）

想像這套系統是一條 **「全自動軟體開發組裝線」**：
1. **接單員（Ticket Intake）**：從 Jira 或 Linear 接到一張需求單。
2. **技術研究員（ResearchAgent）**：先去翻閱現有程式碼，整理出要改哪些檔案、有什麼風險（**只准看不准改**）。
3. **架構規劃師（PlannerAgent）**：列出具體修改步驟與出事時的回滾計畫。
4. **工程師（CoderAgent）與審查員（ReviewerAgent）**：工程師在**隔離的測試沙盒**裡寫程式並跑測試；寫完交給審查員檢查，如果有疏漏，審查員會直接退回請工程師改到好為止。
5. **品管工程師（QAAgent）**：再跑一次完整回歸測試，確保舊功能沒被改壞。
6. **人類守門員（HITL Gate）**：在正式送出 Pull Request 前，系統會暫停並發通知給工程師按「核准」，確保 AI 不會未經同意就把程式碼推上線。

整個過程中，每個人的花費（Token 成本）、耗時（Latency）與是否有越權操作都會被完整紀錄，並且可以一鍵跑 **Eval 體檢報告** 來確認系統穩定度。

---

## 2. 工程架構分層（Ports & Adapters）

```
                   ┌───────────────────────────────────────────┐
                   │   Web Control Plane / REST API / CLI      │
                   │  (stdlib HTTPServer or FastAPI + Uvicorn) │
                   └─────────────────────┬─────────────────────┘
                                         │
                   ┌─────────────────────▼─────────────────────┐
                   │          PipelineService (Orchestrator)    │
                   │  Ticket → Research → Plan → Code ↔ Review │
                   │         → QA → [HITL Gate] → Deploy       │
                   └──┬──────────────┬──────────────┬──────────┘
                      │              │              │
        ┌─────────────▼──┐   ┌───────▼──────┐  ┌────▼─────────────┐
        │   StateStore   │   │  TaskBroker  │  │  AgentRuntime    │
        │ SQLite / PG    │   │ Local /      │  │ Bounded ReAct +  │
        │ Blackboard     │   │ Celery+Redis │  │ JSON Contract    │
        └────────────────┘   └──────────────┘  └────┬─────────────┘
                                                    │
                                       ┌────────────▼────────────┐
                                       │  ToolGateway (RBAC)     │
                                       │  + SandboxWorkspace     │
                                       │  (Subprocess / Docker)  │
                                       └─────────────────────────┘
```

### 關鍵工程細節
- **Task Lifecycle 狀態機**：`PENDING → RUNNING → (RETRYING) → WAITING_APPROVAL → COMPLETED / REJECTED / FAILED`。
- **Least-Privilege Tool RBAC**：`ToolGateway.execute()` 在執行任何工具前驗證 `call.name in spec.allowed_tools`，違規請求回傳 `blocked_by_policy=True` 並寫入安全稽核 Span。
- **Sandbox 防護邊界**：
  - 檔案操作使用 `Path.resolve()` 檢查工作區根目錄，阻擋 `../` Path Traversal。
  - 指令執行僅放行白名單前綴（`python -m unittest`、`pytest`、`ruff check`、`git status`、`git diff`）。
  - Docker 模式額外加上 `--network=none --cap-drop=ALL --memory=256m --cpus=0.5`。
