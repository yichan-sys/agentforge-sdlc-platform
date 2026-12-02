# ADR-002：採用 Blackboard 共享狀態層與 Human-in-the-Loop（HITL）核准閘道

- **狀態**：Accepted
- **背景**：SDLC 多階段 Agent 若僅靠前後文訊息拼接（message passing）傳遞資訊，隨著對話拉長會造成 Context 膨脹、成本飆升，且在任務中斷或等待人工審核後難以從斷點恢復。
- **決策**：
  1. **Versioned Blackboard**：每個階段（Research / Planner / Coder / Reviewer / QA / Deployer）將結構化產物以版本化 Key 寫入共享 `blackboard_entries` 資料表（本機 SQLite WAL / 線上 PostgreSQL）。
  2. **Checkpoint Resume + HITL**：Pipeline 通過 `QAAgent` 驗證後將任務狀態轉為 `WAITING_APPROVAL` 並釋放 Worker 執行緒；工程師透過控制台或 Slack 核准後，再從 Blackboard 讀取完整脈絡接續執行 `DeployerAgent`。
- **結果**：實現跨進程/跨 Worker 的斷點續跑（適用於 Celery 異步環境），並確保所有高風險對外操作（開立 PR、部署通知）皆有人類最終把關。
