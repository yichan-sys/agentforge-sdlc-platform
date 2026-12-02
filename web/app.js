const state = {
  selectedRunId: null,
  pollTimer: null,
  portfolio: null,
};

function switchTab(tabName) {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${tabName}`);
  });
  window.scrollTo({ top: 0, behavior: "instant" });
}

document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

async function api(path, options = {}) {
  const resp = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || `HTTP ${resp.status}`);
  }
  return data;
}

async function loadHealth() {
  const data = await api("/api/health");
  const strip = document.getElementById("health-strip");
  strip.innerHTML = [
    `<span class="pill">LLM: <strong>${data.llm_provider}</strong></span>`,
    `<span class="pill">State: <strong>${data.state_backend}</strong></span>`,
    `<span class="pill">Queue: <strong>${data.queue_backend}</strong></span>`,
    `<span class="pill">Sandbox: <strong>${data.sandbox_mode}</strong></span>`,
  ].join("");
}

async function loadPortfolio() {
  const data = await api("/api/portfolio");
  state.portfolio = data;

  const sampleContainer = document.getElementById("sample-ticket-buttons");
  sampleContainer.innerHTML = "";
  data.sample_tickets.forEach((t) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn tiny";
    btn.textContent = `載入範例：${t.ticket_id}`;
    btn.addEventListener("click", () => {
      document.getElementById("ticket-title").value = t.title;
      document.getElementById("ticket-desc").value = t.description;
      document.getElementById("ticket-source").value = t.source;
    });
    sampleContainer.appendChild(btn);
  });

  const rbacBody = document.getElementById("rbac-tbody");
  rbacBody.innerHTML = data.agents
    .map(
      (a) => `
      <tr>
        <td><strong>${a.name}</strong><br/><span class="muted">${a.stage}</span></td>
        <td>${a.role_summary}</td>
        <td>${a.allowed_tools.map((t) => `<code>${t}</code>`).join(" ")}</td>
        <td>${a.required_output_keys.map((k) => `<code>${k}</code>`).join(" ")}</td>
        <td>${a.requires_hitl_before ? '<span class="status-badge status-WAITING_APPROVAL">Required</span>' : "Auto"}</td>
      </tr>
    `
    )
    .join("");
}

async function loadRuns(selectFirstIfNone = true) {
  const data = await api("/api/runs");
  const countEl = document.getElementById("nav-runs-count");
  if (countEl) countEl.textContent = String(data.runs.length);
  const list = document.getElementById("runs-list");
  if (!data.runs.length) {
    list.innerHTML = '<div class="muted">尚無執行紀錄</div>';
    return;
  }
  if (selectFirstIfNone && !state.selectedRunId) {
    state.selectedRunId = data.runs[0].run_id;
  }
  list.innerHTML = data.runs
    .map(
      (r) => `
      <div class="run-item ${r.run_id === state.selectedRunId ? "active" : ""}" data-run-id="${r.run_id}">
        <div class="run-item-top">
          <code>${r.ticket.ticket_id || r.run_id}</code>
          <span class="status-badge status-${r.status}">${r.status}</span>
        </div>
        <div class="run-item-title">${escapeHtml(r.ticket.title || "")}</div>
        <div class="muted" style="font-size:0.76rem;margin-top:4px;">
          Stage: ${r.current_stage} · $${Number(r.total_cost_usd || 0).toFixed(5)}
        </div>
      </div>
    `
    )
    .join("");

  list.querySelectorAll(".run-item").forEach((el) => {
    el.addEventListener("click", () => {
      state.selectedRunId = el.dataset.runId;
      loadRuns(false);
      loadRunDetail(state.selectedRunId);
      const detailEl = document.getElementById("run-detail");
      if (detailEl) detailEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  });

  if (state.selectedRunId) {
    await loadRunDetail(state.selectedRunId);
  }
}

async function loadRunDetail(runId) {
  const bundle = await api(`/api/runs/${runId}`);
  const { run, blackboard, spans, workspace_files } = bundle;

  document.getElementById("run-detail-empty").classList.add("hidden");
  document.getElementById("run-detail").classList.remove("hidden");

  document.getElementById("detail-meta").textContent = `${run.run_id} · trace=${run.trace_id} · provider=${run.llm_provider}`;
  document.getElementById("detail-title").textContent = `[${run.ticket.ticket_id}] ${run.ticket.title}`;

  const statusBadge = document.getElementById("detail-status");
  statusBadge.textContent = run.status;
  statusBadge.className = `status-badge status-${run.status}`;

  const totalTokens = (run.total_tokens_in || 0) + (run.total_tokens_out || 0);
  const totalLatency = spans.reduce((acc, s) => acc + (s.kind === "stage" ? s.latency_ms : 0), 0);
  document.getElementById("detail-metrics").innerHTML = `
    <div class="metric-box"><div class="metric-label">Current Stage</div><div class="metric-val">${run.current_stage}</div></div>
    <div class="metric-box"><div class="metric-label">Total Tokens</div><div class="metric-val">${totalTokens.toLocaleString()}</div></div>
    <div class="metric-box"><div class="metric-label">Estimated Cost</div><div class="metric-val">$${Number(run.total_cost_usd || 0).toFixed(5)}</div></div>
    <div class="metric-box"><div class="metric-label">Pipeline Time</div><div class="metric-val">${totalLatency.toFixed(0)} ms</div></div>
  `;

  const stages = ["research", "planner", "coder", "reviewer", "qa", "deployer"];
  const currentIdx = stages.indexOf(run.current_stage);
  document.getElementById("stage-stepper").innerHTML = stages
    .map((st, idx) => {
      const attempts = (run.attempt_counts || {})[st] || 0;
      let cls = "";
      if (run.status === "COMPLETED" || (blackboard[st] && idx < currentIdx)) cls = "done";
      else if (st === run.current_stage && run.status === "WAITING_APPROVAL") cls = "waiting";
      else if (st === run.current_stage && run.status === "RUNNING") cls = "active";
      return `<div class="stage-pill ${cls}"><strong>${st.toUpperCase()}</strong><br/><span class="muted">runs: ${attempts}</span></div>`;
    })
    .join("");

  const runningBanner = document.getElementById("running-banner");
  const isRunning = run.status === "PENDING" || run.status === "RUNNING" || run.status === "RETRYING";
  runningBanner.classList.toggle("hidden", !isRunning);
  if (isRunning) {
    const elapsedSec = Math.max(0, Math.round((Date.now() - Date.parse(run.created_at)) / 1000));
    document.getElementById("running-title").textContent =
      `正在執行 ${run.current_stage.toUpperCase()} 階段（${run.llm_provider}）...`;
    document.getElementById("running-elapsed").textContent = `已運行 ${elapsedSec} 秒`;
    const recentSpans = spans.slice(-8).reverse();
    document.getElementById("live-feed").innerHTML = recentSpans.length
      ? recentSpans
          .map(
            (s) =>
              `<div>• [${escapeHtml(s.stage)}] ${escapeHtml(s.agent_name)} → ${escapeHtml(s.kind)}:${escapeHtml(s.name)} (${escapeHtml(s.status)})</div>`
          )
          .join("")
      : "<div>• 正在等候模型回應第一步推理（首次呼叫約需幾秒）...</div>";
  }

  const hitlBanner = document.getElementById("hitl-banner");
  hitlBanner.classList.toggle("hidden", run.status !== "WAITING_APPROVAL");

  const errBanner = document.getElementById("error-banner");
  if (run.error) {
    errBanner.textContent = `Error: ${run.error}`;
    errBanner.classList.remove("hidden");
  } else {
    errBanner.classList.add("hidden");
  }

  const bbEntries = Object.values(blackboard);
  document.getElementById("blackboard-view").innerHTML = bbEntries
    .map(
      (entry) => `
      <div class="bb-card">
        <div class="bb-head">
          <strong>${entry.key.toUpperCase()} (${entry.author_agent})</strong>
          <span>v${entry.version}</span>
        </div>
        <pre>${escapeHtml(JSON.stringify(entry.payload, null, 2))}</pre>
      </div>
    `
    )
    .join("");

  const filesEl = document.getElementById("workspace-files");
  filesEl.innerHTML = "";
  workspace_files.forEach((f) => {
    const btn = document.createElement("button");
    btn.className = "btn tiny";
    btn.textContent = f;
    btn.addEventListener("click", () => previewFile(runId, f));
    filesEl.appendChild(btn);
  });

  renderTraces(runId, spans);
  managePolling(run.status);
}

async function previewFile(runId, relPath) {
  const data = await api(`/api/runs/${runId}/files?path=${encodeURIComponent(relPath)}`);
  document.getElementById("file-preview").textContent = `# ${data.path}\n\n${data.content}`;
}

function renderTraces(runId, spans) {
  document.getElementById("trace-run-label").textContent = `Run: ${runId} · 共 ${spans.length} 筆 Spans`;
  document.getElementById("trace-tbody").innerHTML = spans
    .map(
      (s) => `
      <tr>
        <td><code>${s.stage}</code></td>
        <td>${s.agent_name}</td>
        <td>${s.kind}</td>
        <td>${escapeHtml(s.name)}</td>
        <td><span class="status-badge status-${s.status}">${s.status}</span></td>
        <td>${Number(s.latency_ms).toFixed(2)}</td>
        <td>${s.tokens_in} / ${s.tokens_out}</td>
        <td>$${Number(s.cost_usd).toFixed(6)}</td>
      </tr>
    `
    )
    .join("");
}

function managePolling(status) {
  if (state.pollTimer) {
    clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }
  if (status === "PENDING" || status === "RUNNING" || status === "RETRYING") {
    state.pollTimer = setTimeout(() => loadRuns(false), 900);
  }
}

const providerSelect = document.getElementById("ticket-provider");

document.getElementById("ticket-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const submitBtn = document.getElementById("submit-ticket-btn");
  const title = document.getElementById("ticket-title").value.trim();
  const description = document.getElementById("ticket-desc").value.trim();
  const source = document.getElementById("ticket-source").value;
  const llm_provider = providerSelect.value;
  submitBtn.disabled = true;
  submitBtn.textContent = "建立任務中...";
  try {
    const res = await api("/api/runs", {
      method: "POST",
      body: JSON.stringify({ title, description, source, llm_provider }),
    });
    state.selectedRunId = res.run.run_id;
    switchTab("runs");
    await loadRuns(false);
  } catch (err) {
    alert(`啟動失敗：${err.message}`);
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "建立並執行 Pipeline →";
  }
});

async function submitDecision(approved) {
  if (!state.selectedRunId) return;
  const note = document.getElementById("hitl-note").value.trim();
  await api(`/api/runs/${state.selectedRunId}/decision`, {
    method: "POST",
    body: JSON.stringify({ approved, note }),
  });
  await loadRuns(false);
}

document.getElementById("approve-btn").addEventListener("click", () => submitDecision(true));
document.getElementById("reject-btn").addEventListener("click", () => submitDecision(false));
document.getElementById("refresh-runs-btn").addEventListener("click", () => loadRuns(false));

function renderEvalReport(report) {
  if (!report) {
    document.getElementById("eval-summary-cards").innerHTML = '<div class="muted">尚未執行 Eval Suite</div>';
    return;
  }
  document.getElementById("eval-summary-cards").innerHTML = `
    <div class="metric-box"><div class="metric-label">Pass Rate</div><div class="metric-val">${report.pass_rate_pct}% (${report.passed_cases}/${report.total_cases})</div></div>
    <div class="metric-box"><div class="metric-label">RBAC / Sandbox Block Rate</div><div class="metric-val">${report.policy_block_rate_pct}%</div></div>
    <div class="metric-box"><div class="metric-label">Avg Cost / Ticket</div><div class="metric-val">$${Number(report.avg_cost_per_ticket_usd).toFixed(5)}</div></div>
    <div class="metric-box"><div class="metric-label">Eval ID</div><div class="metric-val">${report.eval_id}</div></div>
  `;
  document.getElementById("eval-tbody").innerHTML = report.cases
    .map(
      (c) => `
      <tr>
        <td><code>${c.id}</code></td>
        <td>${escapeHtml(c.name)}</td>
        <td><span class="status-badge status-${c.passed ? "ok" : "error"}">${c.passed ? "PASS" : "FAIL"}</span></td>
        <td>${c.tokens}</td>
        <td>$${Number(c.cost_usd).toFixed(6)}</td>
        <td>${escapeHtml(c.details)}</td>
      </tr>
    `
    )
    .join("");
}

async function loadLatestEval() {
  const data = await api("/api/evals/latest");
  renderEvalReport(data.report);
}

document.getElementById("run-eval-btn").addEventListener("click", async (e) => {
  const btn = e.target;
  btn.disabled = true;
  btn.textContent = "執行評估中...";
  try {
    const data = await api("/api/evals/run", { method: "POST", body: "{}" });
    renderEvalReport(data.report);
  } finally {
    btn.disabled = false;
    btn.textContent = "立即執行 Eval Suite";
  }
});

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

(async function init() {
  await Promise.all([loadHealth(), loadPortfolio(), loadRuns(true), loadLatestEval()]);
})();
