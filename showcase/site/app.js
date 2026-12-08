"use strict";

(function () {
  const NODE_DETAILS = {
    cortex_mcp: {
      title: "Step 1 · Cortex Core Engine (Verified Facts & Math)",
      what_it_does: "Fetches official public filings, economic series, and market bars, computes every ratio and backtest in Python code, and queries private documents strictly offline.",
      risk_prevented: "Eliminates LLM math hallucinations and forces explicit 'null + reason' honesty whenever source data is missing.",
      enterprise_reuse: "Any enterprise copilot needs a citation-locked Quantitative Truth Layer before generating executive memos or customer replies.",
      technical: {
        module: "private_assistant/mcp/cortex_mcp.py",
        tools: ["get_health", "get_verified_snapshot", "get_markets_digest", "run_backtest", "query_local_vault"],
        kill_switch: "MCP_ENABLED=false",
      },
    },
    aegis: {
      title: "Step 2 · Aegis Policy Gateway (Agent Control Plane)",
      what_it_does: "Enrolls every autonomous agent with a declarative YAML policy, scans payloads for sensitive PII/keys, routes private tasks to local AI, and enforces monthly dollar caps.",
      risk_prevented: "Stops confidential data leakage to third-party APIs and prevents runaway background cloud spend.",
      enterprise_reuse: "Zero-dependency AI DLP & FinOps proxy giving CISOs policy enforcement and CFOs per-team dollar circuit breakers.",
      technical: {
        package: "aegis/ (0 Cortex imports, Python stdlib only)",
        tools: ["authorize_call", "get_savings_report"],
        policies: "aegis/policies/*.yaml (kill_switch: true default)",
      },
    },
    intel_desk: {
      title: "Step 3 · Intelligence Desk (4-Agent Maker + Checker Team)",
      what_it_does: "Coordinates Scout, Analyst, Red-Team, and Weekly Review agents over MCP tools to monitor competitors (10-Ks, press, jobs, pricing) or market triggers.",
      risk_prevented: "Blocks one-sided memos, ungrounded claims, prompt injections in public pages, and future-dated look-ahead leakage.",
      enterprise_reuse: "Reusable B2B competitive-intel and strategy desk enforcing clean separation between drafting and adversarial verification.",
      technical: {
        package: "intel_desk/ (0 direct DB/SQLite imports in agents)",
        agents: ["ScoutAgent", "AnalystAgent", "RedTeamAgent", "SelfReviewAgent"],
        kill_switch: "INTEL_DESK_ENABLED=false",
      },
    },
    proofledger: {
      title: "Step 4 · ProofLedger Evaluator (Counterfactual ROI Engine)",
      what_it_does: "Freezes vetted calls before outcomes occur, compares Rules vs. Local AI vs. Paid Cloud AI vs. Humans, and drafts human-approved proposals when rules exceed 50% noise.",
      risk_prevented: "Eliminates 'AI theater' where teams pay for frontier models that fail to beat simple deterministic heuristics.",
      enterprise_reuse: "Board-ready ROI audit engine quantifying value per AI dollar across underwriting, lead scoring, triage, or research.",
      technical: {
        package: "proofledger/ (0 Cortex imports, SQLite ABORT triggers)",
        tools: ["freeze_prediction", "record_outcome", "record_feedback", "evaluate_roi", "run_weekly_self_review"],
        kill_switch: "PROOFLEDGER_ENABLED=false",
      },
    },
  };

  const VARIANT_LABELS = {
    rule_only: "Simple Rule ($0)",
    local_model: "Local AI on Laptop ($0)",
    cloud_model: "Paid Cloud AI",
    human: "Human Analyst",
  };

  const REASON_LABELS = {
    AUTHORIZED: "Allowed Within Policy",
    PRIVATE_DATA_CLOUD_BLOCKED: "Blocked: Private Data -> Cloud",
    MODEL_TIER_EXCEEDED: "Blocked: Over Approved Budget Tier",
    CLOUD_ESCALATION_DISABLED: "Blocked: Cloud Escalation Off",
    RATE_LIMIT_EXCEEDED: "Blocked: Rate Limit Reached",
    MONTHLY_BUDGET_EXCEEDED: "Blocked: Monthly Dollar Cap Reached",
  };

  const RECOMMENDATION_LABELS = {
    baseline_reference: "Baseline Benchmark",
    keep_local_default: "Keep Free Local Default",
    downgrade_cloud_to_local: "Recommend: Downgrade to Free Local AI",
    keep_manual_cloud_escalation: "Worth Paid Spend (Keep Manual)",
    human_in_loop_positive: "Strong Human Value-Add",
    collect_more_samples: "Need More Samples (Min 5)",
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

  function friendlyVariant(key) {
    return VARIANT_LABELS[key] || String(key || "");
  }

  function friendlyReason(code) {
    return REASON_LABELS[code] || String(code || "");
  }

  function friendlyRecommendation(rec) {
    return RECOMMENDATION_LABELS[rec] || String(rec || "");
  }

  function renderFlywheel(nodeKey) {
    const info = NODE_DETAILS[nodeKey] || NODE_DETAILS.cortex_mcp;
    const box = document.getElementById("flywheel-inspector");
    if (box) {
      box.innerHTML = `
        <div style="font-weight:700;font-size:1rem;margin-bottom:0.75rem;color:var(--text-strong);">${escapeHtml(info.title)}</div>
        <div class="brief-grid">
          <div class="brief-card">
            <div class="brief-label">What It Does</div>
            <div>${escapeHtml(info.what_it_does)}</div>
          </div>
          <div class="brief-card">
            <div class="brief-label">Risk Prevented</div>
            <div>${escapeHtml(info.risk_prevented)}</div>
          </div>
          <div class="brief-card">
            <div class="brief-label">What an Enterprise Reuses</div>
            <div>${escapeHtml(info.enterprise_reuse)}</div>
          </div>
        </div>
        <details class="tech-details">
          <summary>For Engineers: View Technical MCP Boundary &amp; Kill Switch</summary>
          <pre>${escapeHtml(JSON.stringify(info.technical, null, 2))}</pre>
        </details>
      `;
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
      .map(([k, v]) => `<tr><td><code>${escapeHtml(k)}</code></td><td><span class="badge ${v ? "badge-warn" : "badge-good"}">${v ? "Enabled" : "Off by Default (Safe)"}</span></td></tr>`)
      .join("");

    document.getElementById("panel-health").innerHTML = `
      <div class="callout-explain">
        <strong>What you're looking at:</strong> Every autonomous subsystem starts turned <strong>OFF by default</strong> (fail-closed) and runs on a $0.00 local laptop model tuned for fast structured answers without needing GPUs.
      </div>
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Sandbox Safety Check</div><div class="kpi-val">Zero Real User Data</div></div>
        <div class="kpi-card"><div class="kpi-label">Automated Tests Verified</div><div class="kpi-val">${escapeHtml(counts.mocked_python_tests)} Passed (Pre-F)</div></div>
        <div class="kpi-card"><div class="kpi-label">Warm Local AI Speed</div><div class="kpi-val">${escapeHtml((bench.warm_latency_sec || []).join("s / "))}s</div></div>
        <div class="kpi-card"><div class="kpi-label">Structured Output Accuracy</div><div class="kpi-val">${escapeHtml(bench.phase_b5_schema_keys)} Schema Keys</div></div>
      </div>
      <div class="trace-grid">
        <div class="trace-card">
          <h4>Safety Kill Switches (Every Module Off Until Explicitly Enabled)</h4>
          <table><thead><tr><th>System Flag</th><th>Default State</th></tr></thead><tbody>${swRows}</tbody></table>
        </div>
        <div class="trace-card">
          <h4>Real Laptop Benchmark ($0.00 Local Inference)</h4>
          <p><strong>Test Machine:</strong> ${escapeHtml(bench.hardware)}</p>
          <p><strong>Primary Model:</strong> <code>${escapeHtml(bench.primary_model)}</code></p>
          <p><strong>Measured Speed:</strong> ${escapeHtml(bench.cold_latency_sec)}s first load, then 33.3s–39.0s warm (${escapeHtml(bench.json_success_rate)} valid JSON).</p>
          <p><strong>Key Engineering Win:</strong> Turning off hidden thinking fixed ${escapeHtml(bench.think_true_timeout_rate)}.</p>
        </div>
      </div>
    `;
  }

  function renderScorecardPanel(data) {
    const traceRoot = data.intel_desk_trace || {};
    const isLeak = state.deskScenario === "lookahead";
    const run = isLeak ? traceRoot.blocked_lookahead_run : traceRoot.passing_b2b_run;
    const rt = (run && run.red_team) || {};
    const draft = (run && run.draft) || {};
    const scout = (run && run.scout) || {};
    const approved = Boolean(rt.approved);
    const mcpCalls = (traceRoot.mcp_call_log || []).slice(0, 8)
      .map(([srv, tool]) => `<tr><td><code>${escapeHtml(srv)}</code></td><td><code>${escapeHtml(tool)}</code></td></tr>`)
      .join("");

    document.getElementById("panel-scorecard").innerHTML = `
      <div class="callout-explain">
        <strong>What you're looking at:</strong> Our 4-agent B2B Competitive Intelligence team tracks public competitor moves (10-K filings, press releases, job postings, pricing pages). An independent <strong>Red-Team</strong> agent blocks weak or future-dated research before it enters the ledger.
      </div>
      <div class="cta-row" style="margin-bottom:1rem;">
        <button class="btn ${!isLeak ? "btn-primary" : ""}" type="button" id="btn-sc-pass">Clean Competitor Report (SYNTH-ACME — Approved)</button>
        <button class="btn ${isLeak ? "btn-primary" : ""}" type="button" id="btn-sc-leak">Future-Dated Report (SYNTH-LOOKAHEAD — Blocked)</button>
      </div>
      <div class="trace-grid">
        <div class="trace-card">
          <h4>1. Scout Agent (Collects Public Sources)</h4>
          <p><strong>Target Company:</strong> <code>${escapeHtml(scout.subject_id)}</code></p>
          <p><strong>Detected Signal:</strong> <code>${escapeHtml(scout.rule_name)}</code></p>
          <p><strong>Public Sources Used:</strong> ${escapeHtml((scout.source_types_present || []).join(", "))}</p>
        </div>
        <div class="trace-card">
          <h4>2. Analyst Agent (Drafts on Free Local AI)</h4>
          <p><strong>Tier Used:</strong> ${escapeHtml(friendlyVariant(draft.variant))} (<code>${escapeHtml(draft.model_name)}</code>)</p>
          <p><strong>AI Cost:</strong> $${escapeHtml(Number(draft.ai_cost_usd || 0).toFixed(4))}</p>
          <p>${escapeHtml(draft.thesis)}</p>
        </div>
        <div class="trace-card">
          <h4>3. Red-Team Checker (Blocks Flaws Before Save)</h4>
          <p><span class="badge ${approved ? "badge-good" : "badge-bad"}">${approved ? "APPROVED &amp; LOCKED IN LEDGER" : "BLOCKED BY RED-TEAM"}</span></p>
          <p>${approved ? "Verified: counterevidence present, clear invalidation trigger defined, and zero look-ahead dates." : escapeHtml((rt.rejection_reasons || []).join("; "))}</p>
        </div>
      </div>
      <details class="tech-details">
        <summary>For Engineers: Inspect Agent MCP Call Trail (${escapeHtml((traceRoot.mcp_call_log || []).length)} MCP calls logged; 0 direct DB queries)</summary>
        <table><thead><tr><th>MCP Server</th><th>Tool Called</th></tr></thead><tbody>${mcpCalls}</tbody></table>
      </details>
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
    const domainExplainer = state.roiDomain === "competitive_intel"
      ? "All attribution and ROI figures below are simulated on synthetic data against a 40% keyword-alert baseline ($100/hr analyst value). Notice Paid Cloud AI underperformed free Local AI and was flagged for downgrade."
      : "All attribution and ROI figures below are simulated on synthetic data against the S&P 500 (SPY) benchmark on a $10,000 synthetic position size.";

    const rows = Object.entries(variants).map(([vName, st]) => {
      const c = cf[vName] || {};
      const roiTxt = c.incremental_roi_per_ai_dollar != null ? `$${Number(c.incremental_roi_per_ai_dollar).toFixed(2)} / $1 AI` : "$0 tier";
      const recText = friendlyRecommendation(c.recommendation);
      const badgeCls = c.recommendation === "downgrade_cloud_to_local" ? "badge-warn" : (c.recommendation === "keep_local_default" || c.recommendation === "keep_manual_cloud_escalation" ? "badge-good" : "badge-info");
      return `<tr>
        <td><strong>${escapeHtml(friendlyVariant(vName))}</strong><span class="sub-code">${escapeHtml(vName)}</span></td>
        <td>${escapeHtml(st.evaluated_count)} (${escapeHtml(st.sample_status)})</td>
        <td>${escapeHtml(st.avg_lift_over_baseline)}</td>
        <td>$${escapeHtml(Number(st.total_ai_cost_usd || 0).toFixed(4))}</td>
        <td>${escapeHtml(c.incremental_lift_vs_rule)}</td>
        <td>${escapeHtml(roiTxt)}</td>
        <td><span class="badge ${badgeCls}">${escapeHtml(recText)}</span></td>
      </tr>`;
    }).join("");

    document.getElementById("panel-attribution").innerHTML = `
      <div class="callout-explain">
        <strong>What you're looking at:</strong> ${escapeHtml(domainExplainer)}
      </div>
      <div class="cta-row" style="margin-bottom:1rem;">
        <button class="btn ${state.roiDomain === "competitive_intel" ? "btn-primary" : ""}" type="button" id="btn-dom-ci">B2B Competitive Intel (Primary Demo)</button>
        <button class="btn ${state.roiDomain === "markets" ? "btn-primary" : ""}" type="button" id="btn-dom-mkt">Markets vs. S&amp;P 500 (Secondary Demo)</button>
      </div>
      <table>
        <thead>
          <tr><th>Approach</th><th>Sample Size</th><th>Avg Lift vs Baseline</th><th>AI Cost</th><th>Extra Lift vs Rule</th><th>ROI per $1 Spent (Simulated)</th><th>System Recommendation</th></tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
      <h4 style="margin:1.25rem 0 0.35rem;">Weekly Governance Cleanup Proposal (Writes Draft Only — Human Must Approve)</h4>
      <p style="margin:0 0 0.5rem;font-size:0.86rem;color:var(--muted);">Any trigger rule generating more than 50% user noise is flagged here for human review — the system never changes live rules on its own.</p>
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
        <td>${escapeHtml(row.data_scope === "private" ? "Private (DLP Protected)" : "Public")}</td>
        <td><code>${escapeHtml(row.routed_tier)}</code></td>
        <td><span class="badge ${row.decision === "ALLOW" ? "badge-good" : "badge-bad"}">${escapeHtml(row.decision === "ALLOW" ? "ALLOWED" : "BLOCKED")}</span></td>
        <td>${escapeHtml(friendlyReason(row.reason_code))}<span class="sub-code">${escapeHtml(row.reason_code)}</span></td>
        <td>$${escapeHtml(Number(row.actual_cost_usd || 0).toFixed(4))}</td>
      </tr>
    `).join("");

    const sim = state.simResult || {
      message: "Click any test button above to watch Aegis allow safe local calls or block leaks and overspending in real time.",
      decision: "READY",
    };

    document.getElementById("panel-savings").innerHTML = `
      <div class="callout-explain">
        <strong>What you're looking at:</strong> Just like enterprise infrastructure control planes govern production endpoints, <strong>Aegis</strong> sits in front of every AI agent — blocking sensitive data leaks to external clouds and routing routine work locally at $0.00. All cost &amp; savings metrics below are simulated on synthetic data.
      </div>
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Hybrid AI Spend (Simulated)</div><div class="kpi-val">$${escapeHtml(Number(sav.actual_routed_cost_usd || 0).toFixed(4))}</div></div>
        <div class="kpi-card"><div class="kpi-label">Naive All-Cloud Spend (Simulated)</div><div class="kpi-val">$${escapeHtml(Number(sav.naive_all_cloud_cost_usd || 0).toFixed(4))}</div></div>
        <div class="kpi-card"><div class="kpi-label">Cost Reduction (Simulated on Synthetic Data)</div><div class="kpi-val">${escapeHtml(sav.savings_pct != null ? `${sav.savings_pct}% (simulated on synthetic data)` : "N/A")}</div></div>
        <div class="kpi-card"><div class="kpi-label">DLP Blocks (Simulated on Synthetic Data)</div><div class="kpi-val">${escapeHtml(sav.private_cloud_blocks)} Blocked</div></div>
      </div>
      ${sav.simulation_note ? `<div class="inspector-box" style="margin:0.65rem 0 0.85rem;font-size:0.8rem;"><strong>Synthetic Fixture Note:</strong> ${escapeHtml(sav.simulation_note)}</div>` : ""}
      <div class="cta-row" style="margin-bottom:0.85rem;">
        <button class="btn" type="button" id="sim-public">Test Safe: Public 10-K -&gt; Free Local AI</button>
        <button class="btn btn-primary" type="button" id="sim-dlp">Test Leak: Sneak Customer SSN -&gt; Paid Cloud</button>
        <button class="btn" type="button" id="sim-tier">Test Overspend: Request Expensive Frontier Model</button>
      </div>
      <div class="inspector-box" id="sim-box"><strong>Simulated Gateway Decision:</strong><pre style="margin:0.45rem 0 0;font-family:var(--font-mono);font-size:0.79rem;white-space:pre-wrap;">${escapeHtml(JSON.stringify(sim, null, 2))}</pre></div>
      <h4 style="margin:1.15rem 0 0.35rem;">Tamper-Proof Security &amp; Spend Audit Log (Secrets Automatically Redacted)</h4>
      <table>
        <thead><tr><th>Agent Identity</th><th>Detected Data</th><th>Model Tier</th><th>Outcome</th><th>Policy Decision</th><th>Spend</th></tr></thead>
        <tbody>${audits}</tbody>
      </table>
    `;

    document.getElementById("sim-public").addEventListener("click", () => {
      state.simResult = {
        plain_english: "Allowed: payload contains verified public 10-K text only and runs free on local Ollama ($0.00).",
        decision: "ALLOW",
        routed_tier: "local",
        actual_cost_usd: 0.0,
        reason_code: "AUTHORIZED",
      };
      renderSavingsPanel(data);
    });
    document.getElementById("sim-dlp").addEventListener("click", () => {
      state.simResult = {
        plain_english: "BLOCKED: Caller claimed scope was 'public', but Aegis DLP detected an SSN + Bearer token and stopped cloud egress immediately.",
        ...ag.dlp_block_demo,
      };
      renderSavingsPanel(data);
    });
    document.getElementById("sim-tier").addEventListener("click", () => {
      state.simResult = {
        plain_english: "BLOCKED: Analyst agent's YAML policy caps cloud access at cheap_cloud — frontier_cloud is denied.",
        ...ag.tier_ceiling_block_demo,
      };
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
    const pad = 38;
    ctx.clearRect(0, 0, w, h);

    const vals = pts.flatMap((p) => [p.synth_asset, p.spy_baseline]);
    const minV = Math.min(...vals) * 0.98;
    const maxV = Math.max(...vals) * 1.02;
    const xPos = (i) => pad + (i / Math.max(1, pts.length - 1)) * (w - pad * 2);
    const yPos = (v) => h - pad - ((v - minV) / Math.max(0.01, maxV - minV)) * (h - pad * 2);

    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    const gridStroke = isLight ? "rgba(17,24,39,0.10)" : "rgba(161,161,170,0.18)";
    const spyColor = isLight ? "#64748b" : "#94a3b8";
    const assetColor = isLight ? "#4338ca" : "#6366f1";
    const markerColor = isLight ? "#047857" : "#10b981";
    const labelColor = isLight ? "#18181b" : "#e4e4e7";
    const legendColor = isLight ? "#374151" : "#d4d4d8";

    ctx.strokeStyle = gridStroke;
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

    drawLine("spy_baseline", spyColor);
    drawLine("synth_asset", assetColor);

    (cm.markers || []).forEach((m) => {
      const idx = pts.findIndex((p) => p.date === m.date);
      if (idx >= 0) {
        const x = xPos(idx);
        const y = yPos(m.price);
        ctx.fillStyle = markerColor;
        ctx.beginPath();
        ctx.arc(x, y, 5.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = labelColor;
        ctx.font = "12px Segoe UI, sans-serif";
        const clampedX = Math.min(w - 280, Math.max(pad, x - 55));
        const clampedY = Math.max(24, y - 14);
        ctx.fillText(m.label, clampedX, clampedY);
      }
    });

    ctx.fillStyle = legendColor;
    ctx.font = "12px Segoe UI, sans-serif";
    ctx.fillText(`Indigo: ${cm.symbol || "SYNTH"}   |   Slate: ${cm.baseline || "SPY"}`, pad, 20);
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

  function runGuidedTour(tourKey) {
    if (!state.data) return;
    if (tourKey === "dlp") {
      state.simResult = {
        plain_english: "BLOCKED: Caller claimed scope was 'public', but Aegis DLP detected an SSN + Bearer token and stopped cloud egress immediately.",
        ...((state.data.aegis || {}).dlp_block_demo || {}),
      };
      renderSavingsPanel(state.data);
      switchTab("savings");
    } else if (tourKey === "lookahead") {
      state.deskScenario = "lookahead";
      renderScorecardPanel(state.data);
      switchTab("scorecard");
    } else if (tourKey === "roi") {
      state.roiDomain = "competitive_intel";
      renderAttributionPanel(state.data);
      switchTab("attribution");
    }
    const cc = document.getElementById("command-center");
    if (cc && cc.scrollIntoView) {
      cc.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  function applyLocalPreviewLinks() {
    const isLocalPreview =
      window.location.protocol === "file:" ||
      window.location.hostname === "127.0.0.1" ||
      window.location.hostname === "localhost";
    if (!isLocalPreview) return;
    document.querySelectorAll("a[data-local-href]").forEach((el) => {
      const localHref = el.getAttribute("data-local-href");
      if (localHref) el.setAttribute("href", localHref);
    });
  }

  function initThemeToggle() {
    const root = document.documentElement;
    const btn = document.getElementById("lab-theme-toggle");
    let theme = localStorage.getItem("cortex_lab_theme") || "dark";
    function applyTheme(next) {
      theme = next === "light" ? "light" : "dark";
      root.setAttribute("data-theme", theme);
      if (btn) {
        btn.textContent = theme === "light" ? "Dark Mode" : "Light Mode";
        btn.setAttribute("aria-label", theme === "light" ? "Switch to dark mode" : "Switch to light mode");
      }
    }
    applyTheme(theme);
    if (btn) {
      btn.addEventListener("click", () => {
        applyTheme(theme === "light" ? "dark" : "light");
        localStorage.setItem("cortex_lab_theme", theme);
        if (state.data) renderChartsPanel(state.data);
      });
    }
  }

  async function init() {
    initThemeToggle();
    applyLocalPreviewLinks();
    document.querySelectorAll(".node-card").forEach((btn) => {
      btn.addEventListener("click", () => renderFlywheel(btn.dataset.node));
    });
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
    document.querySelectorAll(".tour-card").forEach((btn) => {
      btn.addEventListener("click", () => runGuidedTour(btn.dataset.tour));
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
        stamp.textContent = `Target Subdomain: ${meta.public_hostname || "lab.ambulkar.com"} | Synthetic Sample Mode Only (Zero Private Data)`;
      }
      renderHealthPanel(bundle);
      renderScorecardPanel(bundle);
      renderAttributionPanel(bundle);
      renderSavingsPanel(bundle);
      renderChartsPanel(bundle);
    } catch (err) {
      const healthPanel = document.getElementById("panel-health");
      if (healthPanel) {
        healthPanel.innerHTML = `<div class="inspector-box">Could not load ./demo-data.json (${escapeHtml(err.message)}). Serve showcase/site/ over HTTP (e.g. python -m http.server 8090 --directory showcase/site).</div>`;
      }
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
