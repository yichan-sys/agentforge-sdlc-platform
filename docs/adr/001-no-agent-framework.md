# ADR-001：自建 Bounded ReAct + Function Calling 引擎，不採用現成 Agent 框架

- **狀態**：Accepted
- **背景**：在打造生產級 Ticket-to-Deploy AI 工作流水線時，現成框架（如 LangChain / CrewAI）雖然能快速原型化，但在工程落地常面臨抽象層過厚、難以精確控制 Retry/Timeout 行為、Tool RBAC 權限稽核不易整合，以及版本升級破壞性高等問題。
- **決策**：直接使用 Python 標準函式庫 + 原生 LLM HTTP Function Calling API（Anthropic `/v1/messages` 與 OpenAI `/v1/chat/completions`）實作 `AgentRuntime`：
  1. 明確控制 `max_steps` 上限、指數退避重試與每步 Token / 成本統計。
  2. 在每階段輸出強制執行 JSON Schema / Required Keys 契約檢查，不符合時可即時引導模型自我修正（Self-Correction）。
  3. 透過 `LLMClient` Protocol 抽離模型呼叫，使得 `mock`（離線 Replay）與 `anthropic`/`openai` 可無縫切換於同一條流水線。
- **結果**：Core runtime 零第三方框架依賴、完全可單元測試，且每位團隊工程師都能在 15 分鐘內讀懂整個執行迴圈。
