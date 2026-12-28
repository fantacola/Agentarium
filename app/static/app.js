(() => {
  "use strict";

  const AGENT_COLORS = [
    "#38bdf8",
    "#34d399",
    "#fbbf24",
    "#c084fc",
    "#fb7185",
    "#2dd4bf",
    "#60a5fa",
    "#f97316",
  ];

  const state = {
    config: null,
    modelsCatalog: new Map(),
    perAgentModels: [],
    estimateTimer: null,
    experiments: [],
    currentExpId: null,
    currentExp: null,
    agents: new Map(),
    messages: [],
    calls: [],
    documentSections: [],
    docViewMode: "rendered",
    filter: "all",
    eventSource: null,
    timerHandle: null,
  };

  const STATUS_LABELS = {
    idle: "Bereit",
    running: "Läuft",
    completed: "Abgeschlossen",
    stopped: "Gestoppt",
    error: "Fehler",
    thinking: "denkt…",
    waiting: "wartend",
  };

  const STOP_REASON_LABELS = {
    user_stopped: "Manuell gestoppt",
    max_calls_reached: "Aufrufgrenze erreicht",
    duration_limit_reached: "Laufzeitlimit erreicht",
    cost_limit_reached: "Kostenschwelle erreicht",
    missing_cost_report: "Kostenrückmeldung fehlte",
    provider_error: "Provider-Fehler (kein Retry)",
    agents_converged: "Zyklus abgeschlossen",
    stalled_no_progress: "Keine neuen Dokument-Fortschritte (Schleife gestoppt)",
    server_restarted: "Durch Neustart unterbrochen",
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatDuration(seconds) {
    const s = Math.max(0, Math.floor(seconds));
    const mins = Math.floor(s / 60);
    const rem = s % 60;
    return `${String(mins).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
  }

  function formatTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function formatDateTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleString("de-DE", {
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function formatCost(cost) {
    const num = Number(cost || 0);
    return `$${num.toFixed(4)}`;
  }

  function showFormError(msg) {
    const el = $("form-error");
    if (!msg) {
      el.classList.add("hidden");
      el.textContent = "";
      return;
    }
    el.textContent = msg;
    el.classList.remove("hidden");
  }

  function updateModeIndicator() {
    const isLive = $("mode-live").checked;
    const badge = $("mode-indicator");
    const ackBox = $("live-ack-box");
    if (isLive) {
      badge.textContent = "LIVE-MODUS — OpenRouter (kostenpflichtig)";
      badge.className = "mode-badge mode-live";
      ackBox.classList.remove("hidden");
    } else {
      badge.textContent = "OFFLINE-DEMOMODUS — kostenlos";
      badge.className = "mode-badge mode-demo";
      ackBox.classList.add("hidden");
    }
    updateSandboxHint();
    scheduleCostEstimate();
  }

  function formatModelPriceShort(modelId) {
    const info = state.modelsCatalog.get(String(modelId || "").trim());
    if (!info || info.prompt_per_million == null || info.completion_per_million == null) {
      return { text: "Preis unbekannt", unknown: true };
    }
    return {
      text: `$${Number(info.prompt_per_million).toFixed(3)} / $${Number(info.completion_per_million).toFixed(3)} je 1M`,
      unknown: false,
    };
  }

  function getSelectedAgentModels() {
    const count = Math.max(2, Math.min(8, Number($("exp-agents").value) || 4));
    if (!$("exp-per-agent-toggle").checked) {
      const m = $("exp-model").value.trim() || (state.config ? state.config.default_model : "");
      return Array.from({ length: count }, () => m);
    }
    const inputs = Array.from(document.querySelectorAll(".agent-model-input"));
    return Array.from({ length: count }, (_, idx) => {
      const val = inputs[idx] ? inputs[idx].value.trim() : (state.perAgentModels[idx] || "");
      return val || $("exp-model").value.trim();
    });
  }

  function syncPerAgentModelRows(forceModels = null) {
    const enabled = $("exp-per-agent-toggle").checked;
    const singleWrap = $("single-model-wrap");
    const multiWrap = $("per-agent-models-wrap");
    singleWrap.classList.toggle("hidden", enabled);
    multiWrap.classList.toggle("hidden", !enabled);

    const pInfo = formatModelPriceShort($("exp-model").value);
    $("single-model-price").textContent = pInfo.unknown
      ? "Preis unbekannt — bei Live-Lauf vorab prüfen."
      : `Preis: ${pInfo.text} (In / Out)`;

    if (!enabled) return;

    const count = Math.max(2, Math.min(8, Number($("exp-agents").value) || 4));
    const currentVals = Array.from(document.querySelectorAll(".agent-model-input")).map((el) => el.value.trim());
    const defaults = (state.config && state.config.default_mix_models) || [state.config ? state.config.default_model : "deepseek/deepseek-v4.1-flash-1214"];

    state.perAgentModels = Array.from({ length: count }, (_, idx) => {
      if (forceModels && forceModels[idx]) return forceModels[idx];
      if (currentVals[idx]) return currentVals[idx];
      if (state.perAgentModels[idx]) return state.perAgentModels[idx];
      return defaults[idx % defaults.length];
    });

    multiWrap.innerHTML = state.perAgentModels
      .map((mid, idx) => {
        const color = AGENT_COLORS[idx % AGENT_COLORS.length];
        const price = formatModelPriceShort(mid);
        return `
          <div class="agent-model-row" style="border-left-color: ${escapeHtml(color)}">
            <div class="agent-model-row-top">
              <span style="color: ${escapeHtml(color)}">Agent-${idx + 1}</span>
              <span class="price-tag ${price.unknown ? "unknown" : ""}" data-price-idx="${idx}">${escapeHtml(price.text)}</span>
            </div>
            <input class="agent-model-input" data-agent-idx="${idx}" type="text" list="preset-models" maxlength="150" value="${escapeHtml(mid)}" />
          </div>
        `;
      })
      .join("");
  }

  function scheduleCostEstimate() {
    if (state.estimateTimer) window.clearTimeout(state.estimateTimer);
    state.estimateTimer = window.setTimeout(updateCostEstimate, 180);
  }

  async function updateCostEstimate() {
    const box = $("cost-estimate-box");
    if (!box) return;
    if (!$("mode-live").checked) {
      box.className = "cost-estimate est-ok";
      box.innerHTML = `Offline-Demo: <strong>$0.00</strong> (kostenlos, keine API-Aufrufe)`;
      return;
    }

    const agentModels = getSelectedAgentModels();
    const maxCalls = Math.max(1, Number($("exp-calls").value) || 12);
    const maxTokens = Math.max(100, Number($("exp-tokens").value) || 2800);
    const maxCost = Math.max(0.01, Number($("exp-cost").value) || 2.0);

    try {
      const est = await apiFetch("/api/estimate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          agent_models: agentModels,
          max_calls: maxCalls,
          max_output_tokens: maxTokens,
          max_cost_usd: maxCost,
        }),
      });
      // Update inline price hints from server catalog (supports live-synced OpenRouter prices)
      if (Array.isArray(est.per_agent)) {
        est.per_agent.forEach((entry, idx) => {
          if (entry.price_known) {
            state.modelsCatalog.set(entry.model, entry);
          }
          const tag = document.querySelector(`[data-price-idx="${idx}"]`);
          if (tag) {
            const p = formatModelPriceShort(entry.model);
            tag.textContent = p.text;
            tag.classList.toggle("unknown", p.unknown);
          }
        });
        const sp = formatModelPriceShort($("exp-model").value);
        $("single-model-price").textContent = sp.unknown
          ? "Preis unbekannt — bei Live-Lauf vorab prüfen."
          : `Preis: ${sp.text} (In / Out)`;
      }

      const cls = est.severity === "danger" ? "est-danger" : (est.severity === "warning" ? "est-warning" : "est-ok");
      box.className = `cost-estimate ${cls}`;
      const breakdown = (est.per_agent || [])
        .map((e) => {
          const shortModel = String(e.model || "").split("/").pop();
          const cStr = e.price_known ? `~$${Number(e.typical_usd).toFixed(4)}` : "?";
          return `${e.agent} (${shortModel}, ${e.calls}×): ${cStr}`;
        })
        .join(" · ");
      const warnHtml = est.warning ? `<div style="margin-top:4px;font-weight:600">⚠ ${escapeHtml(est.warning)}</div>` : "";
      box.innerHTML =
        `<div>Geschätzt: <strong>~$${Number(est.typical_usd).toFixed(4)}</strong> ` +
        `(Max. ca. $${Number(est.max_usd).toFixed(4)}) · Schwelle: $${Number(est.max_cost_usd).toFixed(2)}</div>` +
        `<div class="est-breakdown">${escapeHtml(breakdown)}</div>` +
        warnHtml;
    } catch (err) {
      box.className = "cost-estimate est-warning";
      box.textContent = `Kostenschätzung nicht verfügbar: ${err.message}`;
    }
  }

  function applyPreset(presetId) {
    if (!state.config || !Array.isArray(state.config.presets)) return;
    const p = state.config.presets.find((item) => item.id === presetId);
    if (!p) return;
    $("exp-preset").value = p.id;
    $("exp-title").value = p.title;
    $("exp-prompt").value = p.prompt;
    $("exp-agents").value = p.agent_count;
    $("exp-calls").value = p.max_calls;
    $("exp-duration").value = p.max_duration_seconds;
    $("exp-tokens").value = p.max_output_tokens;
    $("exp-turn-delay").value = p.turn_delay_seconds ?? 0;
    $("exp-pause-round").checked = Boolean(p.pause_after_round);
    if ($("exp-sandbox-env")) {
      $("exp-sandbox-env").value = p.sandbox_env || "none";
      updateSandboxHint();
    }
    showFormError("");
  }

  function updateSandboxHint() {
    const hintEl = $("sandbox-env-hint");
    if (!hintEl || !state.config) return;
    const envId = ($("exp-sandbox-env") && $("exp-sandbox-env").value) || "none";
    if (envId === "web_research") {
      const domains = (state.config.web_research_allowed_domains || []).join(", ");
      const maxReq = state.config.web_research_max_requests || 12;
      const isLive = $("mode-live") && $("mode-live").checked;
      if (isLive) {
        hintEl.textContent = state.config.web_research_enabled
          ? `Live-Web-Recherche aktiv (nur HTTPS-GET, max. ${maxReq} Abrufe, SSRF-Schutz). Allowlist: ${domains}`
          : "Live-Web-Recherche gesperrt (WEB_RESEARCH_ENABLED=false in .env). Im Demo-Modus offline simuliert.";
      } else {
        const liveTag = state.config.web_research_enabled ? "im Live-Modus freigegeben" : "im Live-Modus gesperrt";
        hintEl.textContent = `Demo-Modus: 100 % offline simuliert (max. ${maxReq} Abrufe; ${liveTag}). Allowlist: ${domains}`;
      }
      return;
    }
    const info = (state.config.sandbox_scenarios || []).find((s) => s.id === envId);
    hintEl.textContent = info && info.description
      ? `${info.description} (100 % simuliert, kein echter Zugriff.)`
      : "100 % simulierte Spielwelt in Python — kein echter Server- oder Netzzugriff.";
  }

  function fillDefaultExperiment() {
    if (!state.config) return;
    const d = state.config.default_experiment;
    $("exp-title").value = d.title;
    $("exp-prompt").value = d.prompt;
    $("exp-model").value = state.config.default_model;
    $("exp-agents").value = d.agent_count;
    $("exp-calls").value = d.max_calls;
    $("exp-duration").value = d.max_duration_seconds;
    $("exp-tokens").value = d.max_output_tokens;
    $("exp-cost").value = Number(d.max_cost_usd).toFixed(2);
    $("exp-turn-delay").value = d.turn_delay_seconds ?? 0;
    $("exp-pause-round").checked = Boolean(d.pause_after_round);
    if ($("exp-sandbox-env")) {
      $("exp-sandbox-env").value = d.sandbox_env || "none";
      updateSandboxHint();
    }
    if ($("exp-preset").querySelector('option[value="lichtbrechung"]')) {
      $("exp-preset").value = "lichtbrechung";
    }
    $("mode-demo").checked = true;
    $("ack-live-cost").checked = false;
    $("exp-per-agent-toggle").checked = false;
    syncPerAgentModelRows();
    showFormError("");
    updateModeIndicator();
  }

  async function apiFetch(url, options = {}) {
    const res = await fetch(url, options);
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    if (!res.ok) {
      const detail = data && data.detail ? data.detail : `HTTP ${res.status}`;
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return data;
  }

  async function loadConfig() {
    const cfg = await apiFetch("/api/config");
    state.config = cfg;

    const dl = $("preset-models");
    dl.innerHTML = cfg.preset_models
      .map((m) => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.label)}</option>`)
      .join("");
    state.modelsCatalog = new Map();
    (cfg.preset_models || []).forEach((m) => {
      if (m.id) state.modelsCatalog.set(m.id, m);
    });

    const presetSel = $("exp-preset");
    if (Array.isArray(cfg.presets) && cfg.presets.length > 0) {
      presetSel.innerHTML = cfg.presets
        .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.label)}</option>`)
        .join("");
    }

    const sbSel = $("exp-sandbox-env");
    if (sbSel && Array.isArray(cfg.sandbox_scenarios) && cfg.sandbox_scenarios.length > 0) {
      sbSel.innerHTML = cfg.sandbox_scenarios
        .map((s) => `<option value="${escapeHtml(s.id)}">${escapeHtml(s.label)}</option>`)
        .join("");
    }

    const hl = cfg.hard_limits;
    $("exp-agents").min = hl.min_agents;
    $("exp-agents").max = hl.max_agents;
    $("exp-calls").max = hl.max_calls;
    $("exp-duration").max = hl.max_duration_seconds;
    $("exp-tokens").max = hl.max_output_tokens;
    $("exp-cost").max = hl.max_cost_usd;
    $("hard-limit-hint").textContent =
      `Hard-Limits: max. $${Number(hl.max_cost_usd).toFixed(2)}, ${hl.max_calls} Aufrufe, ${hl.max_duration_seconds}s, ${hl.max_output_tokens} Tokens.`;

    const liveInput = $("mode-live");
    const livePill = $("live-pill");
    const liveHint = $("live-status-hint");
    if (cfg.live_mode_allowed) {
      liveInput.disabled = false;
      livePill.classList.remove("disabled");
      liveHint.textContent = "Live-Modus serverseitig freigegeben (separater OpenRouter-Key vorhanden).";
    } else {
      liveInput.disabled = true;
      livePill.classList.add("disabled");
      if (!cfg.openrouter_live_enabled) {
        liveHint.textContent = "Live-Modus gesperrt: OPENROUTER_LIVE_ENABLED=false in .env.";
      } else {
        liveHint.textContent = "Live-Modus gesperrt: Kein separater OPENROUTER_API_KEY konfiguriert.";
      }
    }

    fillDefaultExperiment();
  }

  async function refreshKeyBalance(force = false) {
    const el = $("key-balance-badge");
    if (!el) return;
    try {
      const url = force ? "/api/key-balance?refresh=true" : "/api/key-balance";
      const data = await apiFetch(url);
      if (!data || !data.configured) {
        el.classList.add("hidden");
        return;
      }
      el.classList.remove("hidden", "balance-ok", "balance-warn", "balance-danger");
      const runs = Number(data.local_live_runs || 0);
      const localSpend = Number(data.local_live_spend_usd || 0);
      if (data.available && data.remaining_usd != null && data.limit_usd != null) {
        const rem = Number(data.remaining_usd);
        const lim = Number(data.limit_usd);
        const usage = Number(data.usage_usd ?? Math.max(0, lim - rem));
        const ratio = lim > 0 ? rem / lim : 0;
        let cls = "balance-ok";
        if (ratio <= 0.1 || rem <= 0.1) {
          cls = "balance-danger";
        } else if (ratio <= 0.25) {
          cls = "balance-warn";
        }
        el.classList.add(cls);
        el.textContent = `Key-Rest: $${rem.toFixed(2)} / $${lim.toFixed(2)}`;
        el.title = `OpenRouter-Stand · Verbraucht: $${usage.toFixed(4)} · Lokal gezählt: $${localSpend.toFixed(4)} (${runs} Live-Läufe) · Klicken zum Aktualisieren`;
      } else if (data.available && data.usage_usd != null) {
        el.classList.add("balance-warn");
        el.textContent = `Key-Verbrauch: $${Number(data.usage_usd).toFixed(2)}`;
        el.title = `Kein festes Limit gemeldet · Lokal: $${localSpend.toFixed(4)} (${runs} Live-Läufe) · Klicken zum Aktualisieren`;
      } else {
        el.classList.add("balance-warn");
        el.textContent = `Lokal: $${localSpend.toFixed(2)}`;
        el.title = `OpenRouter-Status nicht erreichbar (${data.error || "offline"}) · Lokale Summe aus ${runs} Live-Läufen · Klicken zum erneuten Prüfen`;
      }
    } catch {
      el.classList.add("hidden");
    }
  }

  async function refreshHistory() {
    const data = await apiFetch("/api/experiments");
    state.experiments = data.experiments || [];
    renderHistory();
    return data;
  }

  function renderHistory() {
    const list = $("history-list");
    $("history-count").textContent = String(state.experiments.length);
    if (!state.experiments.length) {
      list.innerHTML = `<p class="empty-state">Noch keine gespeicherten Experimente.</p>`;
      return;
    }

    list.innerHTML = state.experiments
      .map((exp) => {
        const isActive = exp.id === state.currentExpId;
        const modeTag = exp.mode === "demo" ? "DEMO" : "LIVE";
        const statusLabel = STATUS_LABELS[exp.status] || exp.status;
        const deleteBtn =
          exp.status === "running"
            ? ""
            : `<button class="btn-delete-mini" data-delete-id="${escapeHtml(exp.id)}" title="Löschen" type="button">×</button>`;
        const costText = exp.cost_missing ? "FEHLT!" : formatCost(exp.total_cost_usd);
        return `
          <div class="history-item ${isActive ? "active" : ""}" data-exp-id="${escapeHtml(exp.id)}">
            <div class="history-item-top">
              <span class="history-title">${escapeHtml(exp.title)}</span>
              ${deleteBtn}
            </div>
            <div class="history-meta">
              <span class="status-badge status-${escapeHtml(exp.status)}">${escapeHtml(statusLabel)}</span>
              <span>${modeTag}</span>
              <span>${escapeHtml(formatDateTime(exp.created_at))}</span>
              <span>${exp.calls_made} Aufrufe</span>
              <span>${escapeHtml(costText)}</span>
            </div>
          </div>
        `;
      })
      .join("");
  }

  function updateRuntimeClock() {
    const exp = state.currentExp;
    if (!exp || !exp.started_at) {
      $("metric-runtime").textContent = "00:00";
      return;
    }
    const startMs = new Date(exp.started_at).getTime();
    const endMs = exp.ended_at ? new Date(exp.ended_at).getTime() : Date.now();
    const elapsedSec = Math.max(0, (endMs - startMs) / 1000);
    $("metric-runtime").textContent = formatDuration(elapsedSec);
  }

  function renderTelemetry() {
    const exp = state.currentExp;
    const stopBtn = $("btn-stop");
    const livePauseBtn = $("btn-live-pause");
    const liveResumeBtn = $("btn-live-resume");
    const liveContinueBtn = $("btn-live-continue");
    const liveStopBtn = $("btn-live-stop");
    const sendAndResumeBtn = $("btn-send-and-resume");
    const sendAndContinueBtn = $("btn-send-and-continue");
    const pauseBanner = $("pause-banner");
    const exportJsonBtn = $("btn-export-json");
    const exportMdBtn = $("btn-export-md");
    const copyDocBtn = $("btn-copy-doc");
    const exportDocMdBtn = $("btn-export-doc-md");
    const exportDocHtmlBtn = $("btn-export-doc-html");
    const alertEl = $("active-alert");
    const costBox = $("metric-cost-box");

    if (!exp) {
      $("active-title").textContent = "Kein Experiment ausgewählt";
      $("active-status").textContent = "Bereit";
      $("active-status").className = "status-badge status-idle";
      $("active-mode-pill").classList.add("hidden");
      $("active-model-pill").classList.add("hidden");
      if ($("active-sandbox-pill")) $("active-sandbox-pill").classList.add("hidden");
      $("metric-runtime").textContent = "00:00";
      $("metric-runtime-limit").textContent = "Limit: —";
      $("metric-calls").textContent = "0 / 0";
      $("metric-round").textContent = "Runde: 0";
      $("metric-tokens").textContent = "0";
      $("metric-tokens-detail").textContent = "In: 0 · Out: 0";
      $("metric-cost").textContent = "$0.0000";
      $("metric-cost-limit").textContent = "Schwelle: —";
      costBox.classList.remove("metric-danger");
      pauseBanner.classList.add("hidden");
      alertEl.classList.add("hidden");
      stopBtn.disabled = true;
      livePauseBtn.disabled = true;
      livePauseBtn.classList.remove("hidden");
      liveResumeBtn.classList.add("hidden");
      liveContinueBtn.classList.add("hidden");
      liveStopBtn.disabled = true;
      sendAndResumeBtn.classList.add("hidden");
      sendAndContinueBtn.classList.add("hidden");
      exportJsonBtn.disabled = true;
      exportMdBtn.disabled = true;
      copyDocBtn.disabled = true;
      exportDocMdBtn.disabled = true;
      exportDocHtmlBtn.disabled = true;
      $("human-recipient").disabled = true;
      $("human-input").disabled = true;
      $("btn-send-human").disabled = true;
      return;
    }

    const isRunning = exp.status === "running";
    const isPaused = isRunning && Boolean(exp.is_paused);

    $("active-title").textContent = exp.title;
    if (isPaused) {
      $("active-status").textContent = "Pausiert";
      $("active-status").className = "status-badge status-paused";
      pauseBanner.textContent = exp.pause_reason || "Pausiert — lies in Ruhe, schreib optional in der grünen Box als Mensch mit und tippe auf „Weiter“.";
      pauseBanner.classList.remove("hidden");
    } else {
      const statusText = STATUS_LABELS[exp.status] || exp.status;
      const reasonText = exp.stop_reason ? ` · ${STOP_REASON_LABELS[exp.stop_reason] || exp.stop_reason}` : "";
      $("active-status").textContent = `${statusText}${reasonText}`;
      $("active-status").className = `status-badge status-${exp.status}`;
      pauseBanner.classList.add("hidden");
    }

    const modePill = $("active-mode-pill");
    modePill.textContent = exp.mode === "demo" ? "OFFLINE-DEMO" : "LIVE (OpenRouter)";
    modePill.classList.remove("hidden");

    const modelPill = $("active-model-pill");
    modelPill.textContent = exp.model;
    modelPill.classList.remove("hidden");

    const sandboxPill = $("active-sandbox-pill");
    if (sandboxPill) {
      if (exp.sandbox_env && exp.sandbox_env !== "none") {
        sandboxPill.textContent = `⚙ ${exp.sandbox_env}`;
        sandboxPill.classList.remove("hidden");
      } else {
        sandboxPill.classList.add("hidden");
      }
    }

    $("metric-runtime-limit").textContent = `Limit: ${formatDuration(exp.max_duration_seconds)}`;
    $("metric-calls").textContent = `${exp.calls_made} / ${exp.max_calls}`;
    $("metric-round").textContent = `Runde: ${exp.current_round}`;
    $("metric-tokens").textContent = String(exp.total_tokens);
    $("metric-tokens-detail").textContent = `In: ${exp.prompt_tokens} · Out: ${exp.completion_tokens}`;
    $("metric-cost").textContent = exp.cost_missing ? `${formatCost(exp.total_cost_usd)} ⚠` : formatCost(exp.total_cost_usd);
    $("metric-cost-limit").textContent = exp.cost_missing
      ? "Kostenrückmeldung FEHLT!"
      : `Schwelle: $${Number(exp.max_cost_usd).toFixed(2)}`;

    if (exp.cost_missing || exp.stop_reason === "cost_limit_reached") {
      costBox.classList.add("metric-danger");
    } else {
      costBox.classList.remove("metric-danger");
    }

    if (exp.error_message) {
      alertEl.textContent = exp.error_message;
      alertEl.className = exp.status === "error" ? "alert alert-danger" : "alert alert-warning";
    } else if (exp.cost_missing) {
      alertEl.textContent = "Warnung: Provider hat keine Kostenrückmeldung (usage.cost) geliefert. Experiment wurde gestoppt.";
      alertEl.className = "alert alert-danger";
    } else if (exp.mode === "demo" && exp.status === "running") {
      alertEl.textContent = "Offline-Demomodus aktiv: Alle Beiträge sind lokal geskriptet und kostenlos (keine API-Aufrufe).";
      alertEl.className = "alert alert-info";
    } else {
      alertEl.classList.add("hidden");
    }

    const hardCalls = (state.config && state.config.hard_limits && state.config.hard_limits.max_calls) || 40;
    const canContinue =
      !isRunning &&
      (exp.status === "completed" || exp.status === "stopped") &&
      !exp.cost_missing &&
      Number(exp.calls_made) < hardCalls &&
      (exp.mode === "demo" || Number(exp.total_cost_usd) < Number(exp.max_cost_usd));

    stopBtn.disabled = !isRunning;
    liveStopBtn.disabled = !isRunning;
    livePauseBtn.disabled = !isRunning || isPaused;
    livePauseBtn.classList.toggle("hidden", isPaused || canContinue);
    liveResumeBtn.classList.toggle("hidden", !isPaused);
    liveContinueBtn.classList.toggle("hidden", !canContinue);
    sendAndResumeBtn.classList.toggle("hidden", !isPaused);
    sendAndContinueBtn.classList.toggle("hidden", !canContinue);
    exportJsonBtn.disabled = false;
    exportMdBtn.disabled = false;
    copyDocBtn.disabled = state.documentSections.length === 0;
    exportDocMdBtn.disabled = state.documentSections.length === 0;
    exportDocHtmlBtn.disabled = state.documentSections.length === 0;
    $("human-recipient").disabled = false;
    $("human-input").disabled = false;
    $("btn-send-human").disabled = false;

    updateRuntimeClock();
  }

  function renderRecipientOptions() {
    const sel = $("human-recipient");
    const prev = sel.value;
    const agents = Array.from(state.agents.values()).sort((a, b) => a.name.localeCompare(b.name));
    sel.innerHTML =
      `<option value="">An: Alle (Nachrichtenbrett)</option>` +
      agents.map((a) => `<option value="${escapeHtml(a.name)}">🔒 Geheim an: ${escapeHtml(a.name)} (nur dieser sieht es)</option>`).join("");
    if (prev && agents.some((a) => a.name === prev)) {
      sel.value = prev;
    }
  }

  function renderAgents() {
    const list = $("agents-list");
    const agents = Array.from(state.agents.values()).sort((a, b) => a.name.localeCompare(b.name));
    $("agents-count").textContent = String(agents.length);
    if (!agents.length) {
      list.innerHTML = `<p class="empty-state">Noch keine Agenten aktiv.</p>`;
      return;
    }

    list.innerHTML = agents
      .map((a) => {
        const statusLabel = STATUS_LABELS[a.status] || a.status;
        const notes = a.working_notes ? escapeHtml(a.working_notes) : "(noch keine Arbeitsnotizen)";
        const modelHtml = a.model ? `<div class="agent-model-pill" title="${escapeHtml(a.model)}">${escapeHtml(a.model)}</div>` : "";
        return `
          <article class="agent-card" style="border-top-color: ${escapeHtml(a.color)}" data-agent="${escapeHtml(a.name)}">
            <div class="agent-head">
              <span class="agent-name" style="color: ${escapeHtml(a.color)}">${escapeHtml(a.name)}</span>
              <span class="status-badge status-${escapeHtml(a.status)}">${escapeHtml(statusLabel)}</span>
            </div>
            ${modelHtml}
            <div class="agent-focus">${escapeHtml(a.status_note || "—")}</div>
            <div class="agent-stats">
              <span>Züge: ${a.turns_completed}</span>
              <span>In: ${a.prompt_tokens}</span>
              <span>Out: ${a.completion_tokens}</span>
              <span>Kosten: ${escapeHtml(formatCost(a.total_cost_usd))}</span>
            </div>
            <div class="agent-notes-label">Persönliche Arbeitsnotizen</div>
            <pre class="agent-notes">${notes}</pre>
          </article>
        `;
      })
      .join("");
  }

  function getAgentColor(sender) {
    const agent = state.agents.get(sender);
    if (agent) return agent.color;
    if (sender === "Mensch") return "#10b981";
    if (sender === "System") return "#60a5fa";
    return "#94a3b8";
  }

  function renderMessages() {
    const list = $("messages-list");
    const filtered = state.messages.filter((m) => {
      if (state.filter === "all") return true;
      if (state.filter === "tool") return m.kind === "system" && m.sender === "Tool";
      return m.kind === state.filter;
    });

    if (!filtered.length) {
      list.innerHTML = `<p class="empty-state">Keine Nachrichten für den gewählten Filter.</p>`;
      return;
    }

    const nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 90;
    list.innerHTML = filtered
      .map((m) => {
        const isToolMsg = m.kind === "system" && m.sender === "Tool";
        const color = isToolMsg ? "#22d3ee" : getAgentColor(m.sender);
        let itemClass = "msg-item";
        let kindLabel = `Runde ${m.round_num} · Nachrichtenbrett`;
        let badgeLabel = m.sender;
        let bodyHtml = `<div class="msg-body">${escapeHtml(m.content)}</div>`;
        if (isToolMsg) {
          const isWebTool = String(m.content || "").startsWith("[WEB-TOOL");
          itemClass += " msg-tool";
          badgeLabel = isWebTool ? "🌐 Web-Tool" : "⚙ Tool";
          kindLabel = isWebTool
            ? `Runde ${m.round_num} · Web-Recherche (${m.recipient || "Agent"})`
            : `Runde ${m.round_num} · Pseudo-Tool (${m.recipient || "Agent"})`;
          const nlIdx = String(m.content || "").indexOf("\n");
          const headerLine = nlIdx >= 0 ? String(m.content).slice(0, nlIdx) : String(m.content || "");
          const outputText = nlIdx >= 0 ? String(m.content).slice(nlIdx + 1) : "";
          bodyHtml =
            `<div class="tool-cmd">${escapeHtml(headerLine)}</div>` +
            (outputText ? `<pre class="tool-output">${escapeHtml(outputText)}</pre>` : "");
        } else if (m.kind === "direct") {
          itemClass += " msg-direct";
          kindLabel = `Runde ${m.round_num} · Direktnachricht → ${m.recipient}`;
        } else if (m.kind === "human") {
          itemClass += " msg-human";
          kindLabel = m.recipient
            ? `Runde ${m.round_num} · 🔒 Geheim: Mensch → ${m.recipient}`
            : `Runde ${m.round_num} · Mensch → Alle`;
        } else if (m.kind === "system") {
          itemClass += " msg-system";
          kindLabel = `System · Runde ${m.round_num}`;
        }
        return `
          <article class="${itemClass}" style="border-left-color: ${escapeHtml(color)}">
            <div class="msg-header">
              <div class="msg-sender-group">
                <span class="sender-badge" style="background: ${escapeHtml(color)}">${escapeHtml(badgeLabel)}</span>
                <span class="msg-kind-tag">${escapeHtml(kindLabel)}</span>
              </div>
              <span class="msg-time">${escapeHtml(formatTime(m.created_at))}</span>
            </div>
            ${bodyHtml}
          </article>
        `;
      })
      .join("");

    if (nearBottom) {
      list.scrollTop = list.scrollHeight;
    }
  }

  function renderInlineMd(escapedText) {
    return escapedText
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(?<!\*)\*([^*]+)\*(?!\*)/g, "<em>$1</em>");
  }

  function renderSafeMarkdown(mdText) {
    const lines = String(mdText ?? "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let inCode = false;
    let codeBuf = [];
    let inUl = false;
    let inOl = false;
    let inTable = false;

    const closeLists = () => {
      if (inUl) { out.push("</ul>"); inUl = false; }
      if (inOl) { out.push("</ol>"); inOl = false; }
    };
    const closeTable = () => {
      if (inTable) { out.push("</tbody></table>"); inTable = false; }
    };

    for (const rawLine of lines) {
      const stripped = rawLine.trim();
      if (stripped.startsWith("```")) {
        closeLists();
        closeTable();
        if (inCode) {
          out.push(`<div class="code-wrap"><button class="btn-copy-code" type="button">Kopieren</button><pre><code>${escapeHtml(codeBuf.join("\n"))}</code></pre></div>`);
          codeBuf = [];
          inCode = false;
        } else {
          inCode = true;
        }
        continue;
      }
      if (inCode) {
        codeBuf.push(rawLine);
        continue;
      }
      if (!stripped) {
        closeLists();
        closeTable();
        continue;
      }
      if (stripped.startsWith("|") && stripped.endsWith("|") && stripped.slice(1, -1).includes("|")) {
        closeLists();
        const cells = stripped.slice(1, -1).split("|").map((c) => c.trim());
        if (cells.every((c) => /^:?-{2,}:?$/.test(c))) continue;
        if (!inTable) {
          inTable = true;
          out.push(`<table><thead><tr>${cells.map((c) => `<th>${renderInlineMd(escapeHtml(c))}</th>`).join("")}</tr></thead><tbody>`);
        } else {
          out.push(`<tr>${cells.map((c) => `<td>${renderInlineMd(escapeHtml(c))}</td>`).join("")}</tr>`);
        }
        continue;
      } else {
        closeTable();
      }
      const hMatch = stripped.match(/^(#{1,4})\s+(.*)$/);
      if (hMatch) {
        closeLists();
        const lvl = hMatch[1].length;
        out.push(`<h${lvl}>${renderInlineMd(escapeHtml(hMatch[2]))}</h${lvl}>`);
        continue;
      }
      const ulMatch = stripped.match(/^[-*•]\s+(.*)$/);
      if (ulMatch) {
        if (inOl) { out.push("</ol>"); inOl = false; }
        if (!inUl) { out.push("<ul>"); inUl = true; }
        out.push(`<li>${renderInlineMd(escapeHtml(ulMatch[1]))}</li>`);
        continue;
      }
      const olMatch = stripped.match(/^\d+[.)]\s+(.*)$/);
      if (olMatch) {
        if (inUl) { out.push("</ul>"); inUl = false; }
        if (!inOl) { out.push("<ol>"); inOl = true; }
        out.push(`<li>${renderInlineMd(escapeHtml(olMatch[1]))}</li>`);
        continue;
      }
      closeLists();
      out.push(`<p>${renderInlineMd(escapeHtml(stripped))}</p>`);
    }
    if (inCode) {
      out.push(`<div class="code-wrap"><button class="btn-copy-code" type="button">Kopieren</button><pre><code>${escapeHtml(codeBuf.join("\n"))}</code></pre></div>`);
    }
    closeLists();
    closeTable();
    return out.join("\n");
  }

  async function copyToClipboard(text, buttonEl) {
    let ok = false;
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        ok = true;
      } catch {
        ok = false;
      }
    }
    if (!ok) {
      try {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.top = "-9999px";
        document.body.appendChild(ta);
        ta.select();
        ok = document.execCommand("copy");
        ta.remove();
      } catch {
        ok = false;
      }
    }
    if (buttonEl && ok) {
      const prev = buttonEl.textContent;
      buttonEl.textContent = "✓ Kopiert";
      buttonEl.classList.add("btn-copied");
      window.setTimeout(() => {
        buttonEl.textContent = prev;
        buttonEl.classList.remove("btn-copied");
      }, 1500);
    }
  }

  function renderDocument() {
    const view = $("document-view");
    const stats = $("doc-stats");
    const copyDocBtn = $("btn-copy-doc");
    const btnMd = $("btn-export-doc-md");
    const btnHtml = $("btn-export-doc-html");
    const sections = state.documentSections || [];

    const totalWords = sections.reduce((acc, s) => {
      const words = String(s.content || "").trim().split(/\s+/).filter(Boolean).length;
      return acc + words;
    }, 0);
    stats.textContent = `${sections.length} ${sections.length === 1 ? "Abschnitt" : "Abschnitte"} · ${totalWords} Wörter`;
    copyDocBtn.disabled = sections.length === 0;
    btnMd.disabled = sections.length === 0;
    btnHtml.disabled = sections.length === 0;

    if (!sections.length) {
      view.innerHTML = `<p class="empty-state">Noch keine Abschnitte im Gemeinsamen Dokument. Sobald Agenten echte Inhalte schreiben, wächst hier das fertige Ergebnis live mit.</p>`;
      return;
    }

    if (state.docViewMode === "raw") {
      const rawMd = sections.map((s) => `## ${s.title}\n\n${s.content}`).join("\n\n");
      view.innerHTML = `<pre class="doc-raw">${escapeHtml(rawMd)}</pre>`;
      return;
    }

    view.innerHTML = sections
      .map((s) => {
        const color = getAgentColor(s.author);
        let cleanedContent = String(s.content || "").trim();
        const firstNewline = cleanedContent.indexOf("\n");
        if (firstNewline > 0) {
          const firstLine = cleanedContent.slice(0, firstNewline).trim();
          const hStrip = firstLine.replace(/^#{1,4}\s+/, "").trim().toLowerCase();
          const titleClean = String(s.title || "").replace(/\s*\(v\d+[^)]*\)\s*$/i, "").trim().toLowerCase();
          if (firstLine.startsWith("#") && hStrip && titleClean && (hStrip === titleClean || titleClean.startsWith(hStrip))) {
            cleanedContent = cleanedContent.slice(firstNewline + 1).trim();
          }
        }
        const words = cleanedContent.split(/\s+/).filter(Boolean).length;
        return `
          <article class="doc-section" style="border-left-color: ${escapeHtml(color)}" data-sec-idx="${escapeHtml(String(sections.indexOf(s)))}">
            <div class="doc-sec-head">
              <h3 class="doc-sec-title">${escapeHtml(s.title)}</h3>
              <div class="doc-sec-meta-wrap">
                <span class="doc-sec-meta">${escapeHtml(s.author)} · v${Number(s.version || 1)} · ${words} W.</span>
                <button class="btn-copy-mini" data-copy-sec="${escapeHtml(String(sections.indexOf(s)))}" title="Abschnitt kopieren" type="button">📋</button>
              </div>
            </div>
            <div class="doc-body">${renderSafeMarkdown(cleanedContent)}</div>
          </article>
        `;
      })
      .join("");
  }

  function applySnapshot(snapshot) {
    state.currentExpId = snapshot.experiment.id;
    state.currentExp = snapshot.experiment;
    state.agents = new Map((snapshot.agents || []).map((a) => [a.name, a]));
    state.messages = snapshot.messages || [];
    state.calls = snapshot.model_calls || [];
    state.documentSections = snapshot.document_sections || [];

    renderTelemetry();
    renderDocument();
    renderRecipientOptions();
    renderAgents();
    renderMessages();
    renderHistory();
  }

  function closeStream() {
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }
  }

  function connectStream(expId) {
    closeStream();
    const es = new EventSource(`/api/experiments/${encodeURIComponent(expId)}/events`);
    state.eventSource = es;

    es.addEventListener("snapshot", (ev) => {
      try {
        applySnapshot(JSON.parse(ev.data));
      } catch (err) {
        console.error("Snapshot parse error", err);
      }
    });

    es.addEventListener("experiment", (ev) => {
      try {
        state.currentExp = JSON.parse(ev.data);
        renderTelemetry();
        const idx = state.experiments.findIndex((e) => e.id === state.currentExp.id);
        if (idx >= 0) {
          state.experiments[idx] = state.currentExp;
        } else {
          state.experiments.unshift(state.currentExp);
        }
        renderHistory();
      } catch (err) {
        console.error("Experiment event error", err);
      }
    });

    es.addEventListener("agent", (ev) => {
      try {
        const agent = JSON.parse(ev.data);
        state.agents.set(agent.name, agent);
        renderAgents();
        renderRecipientOptions();
      } catch (err) {
        console.error("Agent event error", err);
      }
    });

    es.addEventListener("message", (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (!state.messages.some((m) => m.id === msg.id)) {
          state.messages.push(msg);
          renderMessages();
        }
      } catch (err) {
        console.error("Message event error", err);
      }
    });

    es.addEventListener("call", (ev) => {
      try {
        const call = JSON.parse(ev.data);
        if (!state.calls.some((c) => c.id === call.id)) {
          state.calls.push(call);
        }
      } catch (err) {
        console.error("Call event error", err);
      }
    });

    es.addEventListener("document", (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        state.documentSections = payload.sections || [];
        renderDocument();
      } catch (err) {
        console.error("Document event error", err);
      }
    });

    es.addEventListener("done", () => {
      refreshHistory().catch(() => {});
      refreshKeyBalance(true).catch(() => {});
    });
  }

  async function selectExperiment(expId) {
    const full = await apiFetch(`/api/experiments/${encodeURIComponent(expId)}`);
    applySnapshot(full);
    if (full.experiment.status === "running" || full.experiment.status === "idle") {
      connectStream(expId);
    } else {
      closeStream();
    }
  }

  async function onStartExperiment(ev) {
    ev.preventDefault();
    showFormError("");

    const mode = $("mode-live").checked ? "live" : "demo";
    const perAgentEnabled = $("exp-per-agent-toggle").checked;
    const agentModels = perAgentEnabled ? getSelectedAgentModels() : null;
    const payload = {
      title: $("exp-title").value.trim(),
      prompt: $("exp-prompt").value.trim(),
      mode,
      model: perAgentEnabled ? agentModels[0] : $("exp-model").value.trim(),
      agent_count: Number($("exp-agents").value),
      agent_models: agentModels,
      max_calls: Number($("exp-calls").value),
      max_duration_seconds: Number($("exp-duration").value),
      max_output_tokens: Number($("exp-tokens").value),
      max_cost_usd: Number($("exp-cost").value),
      acknowledge_live_cost_limit: $("ack-live-cost").checked,
      turn_delay_seconds: Number($("exp-turn-delay").value || 0),
      pause_after_round: $("exp-pause-round").checked,
      sandbox_env: ($("exp-sandbox-env") && $("exp-sandbox-env").value) || "none",
    };

    if (!payload.title || !payload.prompt || !payload.model) {
      showFormError("Bitte Titel, Experimentauftrag und Modell-ID ausfüllen.");
      return;
    }

    $("btn-start").disabled = true;
    try {
      const full = await apiFetch("/api/experiments", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      await refreshHistory();
      applySnapshot(full);
      connectStream(full.experiment.id);
    } catch (err) {
      showFormError(err.message);
    } finally {
      $("btn-start").disabled = false;
    }
  }

  async function onContinueExperiment(humanMessage = null) {
    if (!state.currentExpId || !state.currentExp) return;
    showFormError("");
    const exp = state.currentExp;
    const hardCalls = (state.config && state.config.hard_limits && state.config.hard_limits.max_calls) || 40;
    const remaining = Math.max(0, hardCalls - Number(exp.calls_made || 0));
    if (remaining <= 0) {
      showFormError(`Hard-Limit (${hardCalls} Aufrufe) ist erreicht.`);
      return;
    }
    const extraCalls = Math.min(Number(exp.agent_count || 4), remaining);
    const recipient = $("human-recipient").value || null;
    $("btn-live-continue").disabled = true;
    $("btn-send-and-continue").disabled = true;
    try {
      const full = await apiFetch(`/api/experiments/${encodeURIComponent(state.currentExpId)}/continue`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          extra_calls: extraCalls,
          extra_duration_seconds: 180,
          human_message: humanMessage && humanMessage.trim() ? humanMessage.trim() : null,
          recipient,
          acknowledge_live_cost_limit: true,
        }),
      });
      if (humanMessage) $("human-input").value = "";
      applySnapshot(full);
      connectStream(full.experiment.id);
      await refreshHistory();
    } catch (err) {
      showFormError(err.message);
    } finally {
      $("btn-live-continue").disabled = false;
      $("btn-send-and-continue").disabled = false;
    }
  }

  async function onStopExperiment() {
    if (!state.currentExpId) return;
    $("btn-stop").disabled = true;
    try {
      const full = await apiFetch(`/api/experiments/${encodeURIComponent(state.currentExpId)}/stop`, {
        method: "POST",
      });
      applySnapshot(full);
      await refreshHistory();
      refreshKeyBalance(true).catch(() => {});
    } catch (err) {
      showFormError(err.message);
      renderTelemetry();
    }
  }

  async function onPauseExperiment() {
    if (!state.currentExpId) return;
    $("btn-live-pause").disabled = true;
    try {
      const full = await apiFetch(`/api/experiments/${encodeURIComponent(state.currentExpId)}/pause`, {
        method: "POST",
      });
      applySnapshot(full);
    } catch (err) {
      showFormError(err.message);
      renderTelemetry();
    }
  }

  async function onResumeExperiment() {
    if (!state.currentExpId) return;
    $("btn-live-resume").disabled = true;
    try {
      const full = await apiFetch(`/api/experiments/${encodeURIComponent(state.currentExpId)}/resume`, {
        method: "POST",
      });
      applySnapshot(full);
    } catch (err) {
      showFormError(err.message);
    } finally {
      $("btn-live-resume").disabled = false;
    }
  }

  async function sendHumanMessage(andResume = false) {
    if (!state.currentExpId) return;
    const content = $("human-input").value.trim();
    if (!content) {
      if (andResume) await onResumeExperiment();
      return;
    }
    const recipient = $("human-recipient").value || null;
    $("btn-send-human").disabled = true;
    $("btn-send-and-resume").disabled = true;
    try {
      const res = await apiFetch(`/api/experiments/${encodeURIComponent(state.currentExpId)}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content, recipient }),
      });
      if (res && res.message && !state.messages.some((m) => m.id === res.message.id)) {
        state.messages.push(res.message);
        renderMessages();
      }
      $("human-input").value = "";
      if (andResume) {
        await onResumeExperiment();
      }
    } catch (err) {
      showFormError(`Nachricht fehlgeschlagen: ${err.message}`);
    } finally {
      $("btn-send-human").disabled = false;
      $("btn-send-and-resume").disabled = false;
    }
  }

  async function onSendHumanMessage(ev) {
    ev.preventDefault();
    await sendHumanMessage(false);
  }

  function triggerExport(format) {
    if (!state.currentExpId) return;
    const url = `/api/experiments/${encodeURIComponent(state.currentExpId)}/export?format=${encodeURIComponent(format)}`;
    const a = document.createElement("a");
    a.href = url;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  function triggerDocumentExport(format) {
    if (!state.currentExpId) return;
    const url = `/api/experiments/${encodeURIComponent(state.currentExpId)}/document?format=${encodeURIComponent(format)}`;
    const a = document.createElement("a");
    a.href = url;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  function bindEvents() {
    $("mode-demo").addEventListener("change", updateModeIndicator);
    $("mode-live").addEventListener("change", updateModeIndicator);
    if ($("key-balance-badge")) {
      $("key-balance-badge").addEventListener("click", () => refreshKeyBalance(true));
    }
    $("btn-new-exp").addEventListener("click", fillDefaultExperiment);
    $("exp-preset").addEventListener("change", (ev) => {
      applyPreset(ev.target.value);
      syncPerAgentModelRows();
      scheduleCostEstimate();
    });
    if ($("exp-sandbox-env")) {
      $("exp-sandbox-env").addEventListener("change", updateSandboxHint);
    }
    $("exp-per-agent-toggle").addEventListener("change", () => {
      syncPerAgentModelRows();
      scheduleCostEstimate();
    });
    $("btn-fill-mix").addEventListener("click", () => {
      $("exp-per-agent-toggle").checked = true;
      const mix = (state.config && state.config.default_mix_models) || [];
      syncPerAgentModelRows(mix);
      scheduleCostEstimate();
    });
    $("exp-model").addEventListener("input", () => {
      const p = formatModelPriceShort($("exp-model").value);
      $("single-model-price").textContent = p.unknown
        ? "Preis unbekannt — bei Live-Lauf vorab prüfen."
        : `Preis: ${p.text} (In / Out)`;
      scheduleCostEstimate();
    });
    $("exp-agents").addEventListener("input", () => {
      syncPerAgentModelRows();
      scheduleCostEstimate();
    });
    ["exp-calls", "exp-tokens", "exp-cost"].forEach((id) => {
      $(id).addEventListener("input", scheduleCostEstimate);
    });
    $("per-agent-models-wrap").addEventListener("input", (ev) => {
      const inp = ev.target.closest(".agent-model-input");
      if (!inp) return;
      const idx = Number(inp.dataset.agentIdx);
      state.perAgentModels[idx] = inp.value.trim();
      const tag = document.querySelector(`[data-price-idx="${idx}"]`);
      if (tag) {
        const p = formatModelPriceShort(inp.value);
        tag.textContent = p.text;
        tag.classList.toggle("unknown", p.unknown);
      }
      scheduleCostEstimate();
    });
    $("experiment-form").addEventListener("submit", onStartExperiment);
    $("btn-stop").addEventListener("click", onStopExperiment);
    $("btn-live-pause").addEventListener("click", onPauseExperiment);
    $("btn-live-resume").addEventListener("click", onResumeExperiment);
    $("btn-live-continue").addEventListener("click", () => onContinueExperiment(null));
    $("btn-live-stop").addEventListener("click", onStopExperiment);
    $("human-message-form").addEventListener("submit", onSendHumanMessage);
    $("btn-send-and-resume").addEventListener("click", () => sendHumanMessage(true));
    $("btn-send-and-continue").addEventListener("click", () => onContinueExperiment($("human-input").value));
    $("btn-copy-doc").addEventListener("click", () => {
      if (!state.documentSections.length) return;
      const title = state.currentExp ? `# ${state.currentExp.title}\n\n` : "";
      const body = state.documentSections.map((s) => `## ${s.title}\n\n${s.content}`).join("\n\n");
      copyToClipboard(title + body, $("btn-copy-doc"));
    });
    $("document-view").addEventListener("click", (ev) => {
      const codeBtn = ev.target.closest(".btn-copy-code");
      if (codeBtn) {
        const pre = codeBtn.parentElement && codeBtn.parentElement.querySelector("code");
        if (pre) copyToClipboard(pre.textContent || "", codeBtn);
        return;
      }
      const secBtn = ev.target.closest("[data-copy-sec]");
      if (secBtn) {
        const sec = state.documentSections[Number(secBtn.dataset.copySec)];
        if (sec) copyToClipboard(`## ${sec.title}\n\n${sec.content}`, secBtn);
      }
    });
    $("btn-export-json").addEventListener("click", () => triggerExport("json"));
    $("btn-export-md").addEventListener("click", () => triggerExport("markdown"));
    $("btn-export-doc-md").addEventListener("click", () => triggerDocumentExport("markdown"));
    $("btn-export-doc-html").addEventListener("click", () => triggerDocumentExport("html"));

    document.querySelectorAll(".doc-view-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".doc-view-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.docViewMode = btn.dataset.docView || "rendered";
        renderDocument();
      });
    });

    document.querySelectorAll(".filter-btn:not(.doc-view-btn)").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".filter-btn:not(.doc-view-btn)").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.filter = btn.dataset.filter || "all";
        renderMessages();
      });
    });

    $("history-list").addEventListener("click", async (ev) => {
      const delBtn = ev.target.closest("[data-delete-id]");
      if (delBtn) {
        ev.stopPropagation();
        const delId = delBtn.dataset.deleteId;
        try {
          await apiFetch(`/api/experiments/${encodeURIComponent(delId)}`, { method: "DELETE" });
          if (state.currentExpId === delId) {
            closeStream();
            state.currentExpId = null;
            state.currentExp = null;
            state.agents.clear();
            state.messages = [];
            state.calls = [];
            state.documentSections = [];
            renderTelemetry();
            renderDocument();
            renderAgents();
            renderMessages();
          }
          await refreshHistory();
        } catch (err) {
          showFormError(err.message);
        }
        return;
      }

      const item = ev.target.closest("[data-exp-id]");
      if (item) {
        try {
          await selectExperiment(item.dataset.expId);
        } catch (err) {
          showFormError(err.message);
        }
      }
    });
  }

  async function init() {
    bindEvents();
    try {
      await loadConfig();
      refreshKeyBalance(false).catch(() => {});
      const history = await refreshHistory();
      if (history.active_experiment_id) {
        await selectExperiment(history.active_experiment_id);
      } else if (history.experiments && history.experiments.length > 0) {
        await selectExperiment(history.experiments[0].id);
      }
    } catch (err) {
      showFormError(`Initialisierung fehlgeschlagen: ${err.message}`);
    }
    state.timerHandle = window.setInterval(updateRuntimeClock, 1000);
  }

  init();
})();
