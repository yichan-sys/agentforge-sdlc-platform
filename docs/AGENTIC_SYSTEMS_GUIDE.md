# AgentForge — Agentic Systems 工程設計與實務筆記

這份文件整理了在設計與落地 **Ticket-to-Deploy Multi-Agent SDLC 平台** 時，最核心的架構取捨、驗證防線、成本優化與生產部署原則。

---

## 1. Multi-Agent 三種協作模式與實務組合

| 協作模式 | 白話定位 | 優點 | 在 AgentForge 的實作 |
| :--- | :--- | :--- | :--- |
| **Pipeline（流水線）** | 工廠組裝線（A → B → C） | 順序明確、可控性高、好除錯 | `Research → Planner → Coder → Reviewer → QA → Deployer`（`pipeline/orchestrator.py`） |
| **Blackboard（黑板模式）** | 共用狀態白板 | 省 Token、解耦、支援斷點續跑與版本歷史 | SQLite / PostgreSQL `blackboard_entries`（`state/store.py`） |
| **Message Passing（訊息傳遞）** | 雙向工單與非同步派工 | 適合審查退回重試、跨 Worker 擴展 | `Reviewer → Coder` 退回修正迴圈與 `LocalQueueBroker` / `CeleryBroker`（`queue/broker.py`） |

> **核心原則**：實戰系統不是三選一，而是**用 Pipeline 控主流程、用 Blackboard 存結構化交接產物、用 Message Passing 處理退件重試與非同步佇列**。

---

## 2. Blackboard（短期工作記憶）vs 知識庫 RAG（長期記憶）

- **Blackboard（共享狀態層）**：**單一任務（`run_id`）專屬的短期工作白板**。只存這次任務各階段的結構化 JSON 結論；下一張新 Ticket 會開啟全新白板，避免跨任務上下文污染。
- **Knowledge Base / RAG（知識庫）**：**跨任務的長期記憶**（團隊規範、架構決策、歷史踩坑紀錄）。
- **為什麼 Coding Agent 採 Code-First（程式碼優先）？**
  - 外部 Wiki / Notion 容易與真實程式碼脫節，誤導 AI 寫出過時實作。
  - 現代 SDLC Agent 直接透過唯讀工具（`list_files`、`read_file`、`search_code`）讀取最新 Git Repo 當作第一手真相，並將團隊規範以 **Docs-as-Code**（`AGENTS.md`、`docs/adr/`）跟著程式碼一起版控。

---

## 3. 如何確保 AI「測的是對的」（防止球員兼裁判）

單一 AI 既寫程式又寫測試容易出現 **Reward Hacking**（例如寫出永遠過關的 `assert True` 或偷刪失敗的舊測試）。完整防線分為 5 層：

1. **測資與寫碼隔離（Immutable / Hidden Acceptance Tests）**：`QAAgent` 沒有 `write_file` 權限，正式環境進一步掛載對 `CoderAgent` 隱藏的唯讀 Golden Tests 驗收。
2. **Diff 規則防護**：檢查 `git diff`，禁止刪減既有測試案例或弱化斷言條件。
3. **覆蓋率與變異測試（Coverage & Mutation Testing）**：故意在程式碼中注入小變異（如 `>=` 改 `>`）重跑測試，若測試仍全數通過，代表測試本身無效。
4. **不變量與統計模擬（Property-Based / Monte Carlo）**：特別適用於帳務、跨幣別計算或高規則性遊戲系統，用大量隨機輸入驗證鐵律（負數必報錯、冪等鍵防重複扣款、模擬數值誤差區間）。
5. **Eval Harness 陷阱題 + HITL 閘道**：定期以安全與越權陷阱題驗收系統，並在對外高風險操作（開 PR、部署）前強制由人類工程師把關。

---

## 4. 可觀測性（Observability）、Eval 與成本優化

- **Distributed Trace Waterfall & Spans**：每筆 Run 綁定唯一 `trace_id`，將每次 `stage_start`、`llm`、`tool`、`hitl`、`retry` 事件記錄為獨立 `Span`（含延遲 ms、In/Out Tokens、狀態與預估成本）。
- **Eval Harness 四大指標**：
  1. `Pass Rate`（端到端任務完成率）
  2. `Recovery Rate`（Reviewer 退回後 Coder 自癒成功率）
  3. `Policy Block Rate`（RBAC 越權與 Sandbox 攻擊攔截率，須維持 100%）
  4. `Cost / Latency`（單筆平均成本與耗時，作為模型升降級策略依據）
- **CLI 訂閱模式 vs 企業原生 API（Production）**：
  - **本機開發 / 個人 Demo**：可透過 `gemini -p` / `claude -p` 搭配固定月費或免費額度快速驗證，但 CLI 會額外夾帶系統提示（每步約 5k～15k tokens）且受限於個人額度與並發上限。
  - **企業正式上線**：切換至原生 HTTP API（Anthropic API / Gemini API / **AWS Bedrock**）搭配 **Prompt Caching**，可省去 80% 以上重複輸入 Token，同時滿足高並發與企業資料合規（Zero Data Retention）。

---

## 5. 介面擴充性（Ports & Adapters）

由於核心編排層（`PipelineService`）與外部通道完全解耦，除了內建的 Web Control Plane 與 REST API，亦可直接掛載 **Slack / Telegram Bot**（透過 Long Polling 或 Webhook 接收 `/run` 指令、推播階段進度卡片，並在手機端以 Inline Keyboard 按鈕搭配 User ID 白名單完成 HITL 核准）。
