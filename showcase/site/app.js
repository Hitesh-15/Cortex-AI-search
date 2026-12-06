"use strict";

(function () {
  const NODE_DETAILS = {
    cortex_mcp: {
      role: "System 1 — Cortex Core MCP (private_assistant/mcp/cortex_mcp.py)",
      tools: ["get_health", "get_verified_snapshot", "get_markets_digest", "run_backtest", "query_local_vault"],
      controls: "Kill switch MCP_ENABLED=false; returns null + missing_reason on absent fields; Vault refuses non-loopback or non-stdio callers.",
      enterprise_reuse: "Citation-locked Quantitative Truth Layer eliminating hallucinated financial metrics and unsafe RAG exfiltration.",
    },
    aegis: {
      role: "System 2 — Aegis Policy & Spend Gateway (aegis/)",
      tools: ["authorize_call", "get_savings_report"],
      controls: "Zero Cortex imports; YAML policies with kill_switch: true default; DLP upgrades private text to local-only; append-only SQLite audit log.",
      enterprise_reuse: "Drop-in AI DLP & FinOps proxy giving CISOs privacy guarantees and CFOs per-agent monthly budget circuit breakers.",
    },
    proofledger: {
      role: "System 3 — ProofLedger Evaluation & ROI Engine (proofledger/)",
      tools: ["freeze_prediction", "record_outcome", "record_feedback", "evaluate_roi", "run_weekly_self_review"],
      controls: "SQLite BEFORE UPDATE/DELETE ABORT triggers; 1:1 outcome deduplication; weekly >50% noise review writes human-only proposals.",
      enterprise_reuse: "Anti-'AI theater' ROI audit framework comparing deterministic rules vs. local AI vs. paid cloud vs. human calls.",
    },
    intel_desk: {
      role: "System 4 — Intelligence Desk (intel_desk/)",
      tools: ["ScoutAgent", "AnalystAgent", "RedTeamAgent", "SelfReviewAgent"],
      controls: "Zero direct DB/SQLite imports; B2B public sources allowlisted (10-K, press, jobs, pricing); Red-Team blocks look-ahead bias before freeze.",
      enterprise_reuse: "Zero-trust multi-agent strategy & competitive-intel workflow with Maker -> Red-Team Checker separation of duties.",
    },
  };

  let state = {
    data: null,
    activeTab: "health",
    deskScenario: "pass",
    roiDomain: "competitive_intel",
    simResult: null,
  };

  function escapeHtml(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderFlywheel(nodeKey) {
    const info = NODE_DETAILS[nodeKey] || NODE_DETAILS.cortex_mcp;
    const box = document.getElementById("flywheel-inspector");
    if (box) {
      box.textContent = JSON.stringify(info, null, 2);
    }
    document.querySelectorAll(".node-card").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.node === nodeKey);
    });
  }

  function renderHealthPanel(data) {
    const h = data.health || {};
    const bench = h.measured_local_llm_benchmark || {};
    const counts = h.verified_suite_counts || {};
    const switches = h.kill_switches || {};
    const swRows = Object.entries(switches)
      .map(([k, v]) => `<tr><td><code>${escapeHtml(k)}</code></td><td><span class="badge ${v ? "badge-warn" : "badge-good"}">${v ? "true" : "false (fail-closed)"}</span></td></tr>`)
      .join("");

    document.getElementById("panel-health").innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Sandbox Status</div><div class="kpi-val">${escapeHtml(h.status || "healthy")}</div></div>
        <div class="kpi-card"><div class="kpi-label">Mocked Tests Verified</div><div class="kpi-val">${escapeHtml(counts.mocked_python_tests)} / ${escapeHtml(counts.mocked_python_tests)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Warm Local MoE Latency</div><div class="kpi-val">${escapeHtml((bench.warm_latency_sec || []).join("s / "))}s</div></div>
        <div class="kpi-card"><div class="kpi-label">Phase B5 Memo Schema</div><div class="kpi-val">${escapeHtml(bench.phase_b5_schema_keys)} keys</div></div>
      </div>
      <div class="trace-grid">
        <div class="trace-card">
          <h4>Default Fail-Closed Kill Switches</h4>
          <table><thead><tr><th>Flag</th><th>Default State</th></tr></thead><tbody>${swRows}</tbody></table>
        </div>
        <div class="trace-card">
          <h4>Measured 32 GB CPU Benchmark ($0.00)</h4>
          <p><strong>Host:</strong> ${escapeHtml(bench.hardware)}</p>
          <p><strong>Primary Model:</strong> <code>${escapeHtml(bench.primary_model)}</code></p>
          <p><strong>Cold Load+Eval:</strong> ${escapeHtml(bench.cold_latency_sec)}s | <strong>Success:</strong> ${escapeHtml(bench.json_success_rate)}</p>
          <p><strong>Think=True Failure Mode:</strong> ${escapeHtml(bench.think_true_timeout_rate)}</p>
        </div>
      </div>
    `;
  }

  function renderScorecardPanel(data) {
    const traceRoot = data.intel_desk_trace || {};
    const run = state.deskScenario === "lookahead" ? traceRoot.blocked_lookahead_run : traceRoot.passing_b2b_run;
    const rt = (run && run.red_team) || {};
    const draft = (run && run.draft) || {};
    const scout = (run && run.scout) || {};
    const approved = Boolean(rt.approved);
    const mcpCalls = (traceRoot.mcp_call_log || []).slice(0, 10)
      .map(([srv, tool]) => `<tr><td><code>${escapeHtml(srv)}</code></td><td><code>${escapeHtml(tool)}</code></td></tr>`)
      .join("");

    document.getElementById("panel-scorecard").innerHTML = `
      <div class="cta-row" style="margin-bottom:1rem;">
        <button class="btn ${state.deskScenario === "pass" ? "btn-primary" : ""}" type="button" id="btn-sc-pass">Primary B2B Pass (SYNTH-ACME)</button>
        <button class="btn ${state.deskScenario === "lookahead" ? "btn-primary" : ""}" type="button" id="btn-sc-leak">Look-Ahead Rejection Test (SYNTH-LOOKAHEAD)</button>
      </div>
      <div class="trace-grid">
        <div class="trace-card">
          <h4>1. Scout Agent (Public Only)</h4>
          <p><strong>Subject:</strong> <code>${escapeHtml(scout.subject_id)}</code></p>
          <p><strong>Rule:</strong> <code>${escapeHtml(scout.rule_name)}</code></p>
          <p><strong>Sources:</strong> ${escapeHtml((scout.source_types_present || []).join(", "))}</p>
        </div>
        <div class="trace-card">
          <h4>2. Analyst Agent (Local Default)</h4>
          <p><strong>Model:</strong> <code>${escapeHtml(draft.model_name)}</code> (${escapeHtml(draft.variant)})</p>
          <p><strong>Spend:</strong> $${escapeHtml(Number(draft.ai_cost_usd || 0).toFixed(4))}</p>
          <p>${escapeHtml(draft.thesis)}</p>
        </div>
        <div class="trace-card">
          <h4>3. Red-Team Pre-Freeze Gate</h4>
          <p><span class="badge ${approved ? "badge-good" : "badge-bad"}">${escapeHtml(rt.code || (approved ? "FROZEN" : "REJECTED"))}</span></p>
          <p>${approved ? "Verified counterevidence, invalidation triggers & all filing dates <= as_of_date." : escapeHtml((rt.rejection_reasons || []).join("; "))}</p>
        </div>
      </div>
      <h4 style="margin:1.1rem 0 0.4rem;">Recent In-Process MCP Bus Call Log (Zero Direct DB Access)</h4>
      <table><thead><tr><th>MCP Server</th><th>Tool Invoked</th></tr></thead><tbody>${mcpCalls}</tbody></table>
    `;

    document.getElementById("btn-sc-pass").addEventListener("click", () => {
      state.deskScenario = "pass";
      renderScorecardPanel(data);
    });
    document.getElementById("btn-sc-leak").addEventListener("click", () => {
      state.deskScenario = "lookahead";
      renderScorecardPanel(data);
    });
  }

  function renderAttributionPanel(data) {
    const pl = data.proofledger || {};
    const roi = (pl.domains || {})[state.roiDomain] || {};
    const variants = roi.variants || {};
    const cf = roi.counterfactual_vs_rule || {};
    const prop = pl.weekly_proposal || {};

    const rows = Object.entries(variants).map(([vName, st]) => {
      const c = cf[vName] || {};
      const roiTxt = c.incremental_roi_per_ai_dollar != null ? `$${Number(c.incremental_roi_per_ai_dollar).toFixed(2)}` : "$0 tier";
      return `<tr>
        <td><code>${escapeHtml(vName)}</code></td>
        <td>${escapeHtml(st.evaluated_count)} (${escapeHtml(st.sample_status)})</td>
        <td>${escapeHtml(st.avg_lift_over_baseline)}</td>
        <td>$${escapeHtml(Number(st.total_ai_cost_usd || 0).toFixed(4))}</td>
        <td>${escapeHtml(c.incremental_lift_vs_rule)}</td>
        <td>${escapeHtml(roiTxt)}</td>
        <td><span class="badge badge-info">${escapeHtml(c.recommendation)}</span></td>
      </tr>`;
    }).join("");

    document.getElementById("panel-attribution").innerHTML = `
      <div class="cta-row" style="margin-bottom:1rem;">
        <button class="btn ${state.roiDomain === "competitive_intel" ? "btn-primary" : ""}" type="button" id="btn-dom-ci">B2B Competitive Intel (40% Baseline)</button>
        <button class="btn ${state.roiDomain === "markets" ? "btn-primary" : ""}" type="button" id="btn-dom-mkt">Markets Research (SPY Baseline)</button>
      </div>
      <table>
        <thead>
          <tr><th>Variant</th><th>Evaluated N</th><th>Avg Lift</th><th>AI Spend</th><th>Inc. Lift vs Rule</th><th>ROI / AI $</th><th>Governance Action</th></tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
      <h4 style="margin:1.2rem 0 0.35rem;">Weekly Self-Review Proposal Output (AUTO_APPLIED: ${escapeHtml(String(prop.auto_applied).toUpperCase())})</h4>
      <div class="proposal-pre">${escapeHtml(prop.proposal_markdown || "No proposal triggered.")}</div>
    `;

    document.getElementById("btn-dom-ci").addEventListener("click", () => {
      state.roiDomain = "competitive_intel";
      renderAttributionPanel(data);
    });
    document.getElementById("btn-dom-mkt").addEventListener("click", () => {
      state.roiDomain = "markets";
      renderAttributionPanel(data);
    });
  }

  function renderSavingsPanel(data) {
    const ag = data.aegis || {};
    const sav = ag.savings_report || {};
    const audits = (ag.recent_audit_log || []).map((row) => `
      <tr>
        <td><code>${escapeHtml(row.agent_id)}</code></td>
        <td><code>${escapeHtml(row.data_scope)}</code></td>
        <td><code>${escapeHtml(row.routed_tier)}</code></td>
        <td><span class="badge ${row.decision === "ALLOW" ? "badge-good" : "badge-bad"}">${escapeHtml(row.decision)}</span></td>
        <td><code>${escapeHtml(row.reason_code)}</code></td>
        <td>$${escapeHtml(Number(row.actual_cost_usd || 0).toFixed(4))}</td>
      </tr>
    `).join("");

    const sim = state.simResult || {
      label: "Select a simulated payload above to preview Aegis DLP & Tier routing.",
      code: "READY",
      allowed: true,
    };

    document.getElementById("panel-savings").innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Actual Hybrid Spend</div><div class="kpi-val">$${escapeHtml(Number(sav.actual_routed_cost_usd || 0).toFixed(4))}</div></div>
        <div class="kpi-card"><div class="kpi-label">Naive Frontier Baseline</div><div class="kpi-val">$${escapeHtml(Number(sav.naive_all_cloud_cost_usd || 0).toFixed(4))}</div></div>
        <div class="kpi-card"><div class="kpi-label">Logged Cost Savings</div><div class="kpi-val">${escapeHtml(sav.savings_pct != null ? `${sav.savings_pct}%` : "N/A")}</div></div>
        <div class="kpi-card"><div class="kpi-label">Private Leak Blocks</div><div class="kpi-val">${escapeHtml(sav.private_cloud_blocks)}</div></div>
      </div>
      <div class="cta-row" style="margin-bottom:0.85rem;">
        <button class="btn" type="button" id="sim-public">Simulate: Public 10-K -> Local</button>
        <button class="btn" type="button" id="sim-dlp">Simulate: Disguised SSN -> Cloud (DLP)</button>
        <button class="btn" type="button" id="sim-tier">Simulate: Frontier Cloud (Over Ceiling)</button>
      </div>
      <div class="inspector-box" id="sim-box">${escapeHtml(JSON.stringify(sim, null, 2))}</div>
      <h4 style="margin:1.15rem 0 0.35rem;">Append-Only Redacted Audit Log (${escapeHtml(sav.data_source)})</h4>
      <table>
        <thead><tr><th>Agent</th><th>Scope</th><th>Tier</th><th>Decision</th><th>Reason Code</th><th>Cost</th></tr></thead>
        <tbody>${audits}</tbody>
      </table>
    `;

    document.getElementById("sim-public").addEventListener("click", () => {
      state.simResult = { scenario: "public_10k_default", allowed: true, decision: "ALLOW", routed_tier: "local", actual_cost_usd: 0.0, reason_code: "AUTHORIZED" };
      renderSavingsPanel(data);
    });
    document.getElementById("sim-dlp").addEventListener("click", () => {
      state.simResult = ag.dlp_block_demo;
      renderSavingsPanel(data);
    });
    document.getElementById("sim-tier").addEventListener("click", () => {
      state.simResult = ag.tier_ceiling_block_demo;
      renderSavingsPanel(data);
    });
  }

  function renderChartsPanel(data) {
    const cm = data.charts_and_macro || {};
    const macroEl = document.getElementById("macro-cards");
    macroEl.innerHTML = (cm.macro_cards || []).map((c) => `
      <div class="kpi-card">
        <div class="kpi-label">${escapeHtml(c.series_id)} · ${escapeHtml(c.title)}</div>
        <div class="kpi-val">${escapeHtml(c.value)}</div>
        <div class="kpi-label">${escapeHtml(c.delta)} (${escapeHtml(c.source)})</div>
      </div>
    `).join("");

    const canvas = document.getElementById("showcase-chart");
    if (!canvas || !canvas.getContext) return;
    const ctx = canvas.getContext("2d");
    const pts = cm.series || [];
    if (!pts.length) return;

    const w = canvas.width;
    const h = canvas.height;
    const pad = 36;
    ctx.clearRect(0, 0, w, h);

    const vals = pts.flatMap((p) => [p.synth_asset, p.spy_baseline]);
    const minV = Math.min(...vals) * 0.98;
    const maxV = Math.max(...vals) * 1.02;
    const xPos = (i) => pad + (i / Math.max(1, pts.length - 1)) * (w - pad * 2);
    const yPos = (v) => h - pad - ((v - minV) / Math.max(0.01, maxV - minV)) * (h - pad * 2);

    ctx.strokeStyle = "rgba(148,163,184,0.18)";
    ctx.lineWidth = 1;
    for (let g = 0; g < 4; g += 1) {
      const y = pad + (g / 3) * (h - pad * 2);
      ctx.beginPath();
      ctx.moveTo(pad, y);
      ctx.lineTo(w - pad, y);
      ctx.stroke();
    }

    function drawLine(key, color) {
      ctx.strokeStyle = color;
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      pts.forEach((p, idx) => {
        const x = xPos(idx);
        const y = yPos(p[key]);
        if (idx === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();
    }

    drawLine("spy_baseline", "#94a3b8");
    drawLine("synth_asset", "#38bdf8");

    (cm.markers || []).forEach((m) => {
      const idx = pts.findIndex((p) => p.date === m.date);
      if (idx >= 0) {
        const x = xPos(idx);
        const y = yPos(m.price);
        ctx.fillStyle = "#34d399";
        ctx.beginPath();
        ctx.arc(x, y, 5.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#e2e8f0";
        ctx.font = "12px Segoe UI, sans-serif";
        ctx.fillText(m.label, Math.min(w - 260, Math.max(pad, x - 40)), Math.max(20, y - 12));
      }
    });

    ctx.fillStyle = "#94a3b8";
    ctx.font = "12px Segoe UI, sans-serif";
    ctx.fillText(`Blue: ${cm.symbol || "SYNTH"}   |   Gray: ${cm.baseline || "SPY"}`, pad, 20);
  }

  function switchTab(tabKey) {
    state.activeTab = tabKey;
    document.querySelectorAll(".tab-btn").forEach((b) => {
      const active = b.dataset.tab === tabKey;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", String(active));
    });
    document.querySelectorAll(".panel").forEach((p) => {
      p.classList.toggle("active", p.id === `panel-${tabKey}`);
    });
    if (tabKey === "charts" && state.data) {
      renderChartsPanel(state.data);
    }
  }

  async function init() {
    document.querySelectorAll(".node-card").forEach((btn) => {
      btn.addEventListener("click", () => renderFlywheel(btn.dataset.node));
    });
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
    renderFlywheel("cortex_mcp");

    try {
      const resp = await fetch("./demo-data.json");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const bundle = await resp.json();
      state.data = bundle;
      const meta = bundle.meta || {};
      const stamp = document.getElementById("meta-stamp");
      if (stamp) {
        stamp.textContent = `Target Host: ${meta.public_hostname || "lab.ambulkar.com"} | synthetic_only=${Boolean(meta.synthetic_only)} | private_data_touched=${Boolean(meta.private_data_touched)}`;
      }
      renderHealthPanel(bundle);
      renderScorecardPanel(bundle);
      renderAttributionPanel(bundle);
      renderSavingsPanel(bundle);
      renderChartsPanel(bundle);
    } catch (err) {
      const healthPanel = document.getElementById("panel-health");
      if (healthPanel) {
        healthPanel.innerHTML = `<div class="inspector-box">Could not load ./demo-data.json (${escapeHtml(err.message)}). Serve showcase/site/ over HTTP (e.g. python -m http.server 8080).</div>`;
      }
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
