import { apiFetch } from "../api.js";
import { showToast } from "../components/modals.js";
import { pickLocalized, t } from "../i18n.js";
import { icon } from "../icons.js";
import { escapeHtml } from "../markdown.js";
import { $, AGENT_COLORS, state } from "../state.js";

export function showFormError(msg) {
  const el = $("form-error");
  if (!el) return;
  if (!msg) {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }
  el.textContent = msg;
  el.classList.remove("hidden");
}

function formatModelPriceShort(modelId) {
  const info = state.modelsCatalog.get(String(modelId || "").trim());
  if (!info || info.prompt_per_million == null || info.completion_per_million == null) {
    return { text: t("cr.priceUnknownShort"), unknown: true };
  }
  return {
    text: `$${Number(info.prompt_per_million).toFixed(3)} / $${Number(info.completion_per_million).toFixed(3)} / 1M`,
    unknown: false,
  };
}

export function getSelectedAgentModels() {
  const count = Math.max(2, Math.min(8, Number($("exp-agents").value) || 4));
  if (!$("exp-per-agent-toggle").checked) {
    const m = $("exp-model").value.trim() || (state.config ? state.config.default_model : "");
    return Array.from({ length: count }, () => m);
  }
  const inputs = Array.from(document.querySelectorAll(".agent-model-input"));
  return Array.from({ length: count }, (_, idx) => {
    const val = inputs[idx] ? inputs[idx].value.trim() : state.perAgentModels[idx] || "";
    return val || $("exp-model").value.trim();
  });
}

export function syncPerAgentModelRows(forceModels = null) {
  const enabled = $("exp-per-agent-toggle").checked;
  const singleWrap = $("single-model-wrap");
  const multiWrap = $("per-agent-models-wrap");
  singleWrap.classList.toggle("hidden", enabled);
  multiWrap.classList.toggle("hidden", !enabled);

  const pInfo = formatModelPriceShort($("exp-model").value);
  $("single-model-price").textContent = pInfo.unknown
    ? t("cr.priceUnknown")
    : t("cr.priceLabel", { p: pInfo.text });

  if (!enabled) return;

  const count = Math.max(2, Math.min(8, Number($("exp-agents").value) || 4));
  const currentVals = Array.from(document.querySelectorAll(".agent-model-input")).map((el) => el.value.trim());
  const defaults =
    (state.config && state.config.default_mix_models) ||
    [state.config ? state.config.default_model : "deepseek/deepseek-v4.1-flash-1214"];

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
            <span style="color: ${escapeHtml(color)}; font-weight: 600">Agent-${idx + 1}</span>
            <span class="price-tag ${price.unknown ? "unknown" : ""}" data-price-idx="${idx}">${escapeHtml(price.text)}</span>
          </div>
          <input class="input agent-model-input" data-agent-idx="${idx}" type="text" list="preset-models" maxlength="150" value="${escapeHtml(mid)}" />
        </div>
      `;
    })
    .join("");
}

function updateBriefingsCountPill() {
  const pill = $("briefings-count-pill");
  const detailsEl = $("briefings-details");
  const clearBtn = $("btn-clear-briefings");
  const active = (state.agentBriefings || []).filter((b) => String(b || "").trim().length > 0).length;
  if (pill) pill.textContent = t("cr.briefingsActive", { n: active });
  if (detailsEl) detailsEl.classList.toggle("has-active", active > 0);
  if (clearBtn) clearBtn.classList.toggle("hidden", active === 0);
}

export function clearAgentBriefings({ closePanel = true } = {}) {
  syncAgentBriefingRows([]);
  const detailsEl = $("briefings-details");
  if (closePanel && detailsEl) detailsEl.open = false;
}

export function syncAgentBriefingRows(forceBriefings = null) {
  const wrap = $("agent-briefings-wrap");
  if (!wrap) return;
  const count = Math.max(2, Math.min(8, Number($("exp-agents").value) || 4));
  const currentVals = Array.from(wrap.querySelectorAll(".agent-briefing-input")).map((el) => el.value);

  state.agentBriefings = Array.from({ length: count }, (_, idx) => {
    if (forceBriefings !== null) return forceBriefings[idx] || "";
    if (currentVals[idx] !== undefined) return currentVals[idx];
    return state.agentBriefings[idx] || "";
  });

  wrap.innerHTML = state.agentBriefings
    .map((txt, idx) => {
      const color = AGENT_COLORS[idx % AGENT_COLORS.length];
      const name = `Agent-${idx + 1}`;
      return `
        <div class="briefing-row" style="border-left-color: ${escapeHtml(color)}">
          <label class="field-label" style="color: ${escapeHtml(color)}" for="agent-briefing-${idx}">${escapeHtml(t("cr.briefingLabel", { name }))}</label>
          <textarea id="agent-briefing-${idx}" class="input textarea agent-briefing-input" data-briefing-idx="${idx}" rows="2" maxlength="4000" placeholder="${escapeHtml(t("cr.briefingPh", { name }))}">${escapeHtml(txt)}</textarea>
        </div>
      `;
    })
    .join("");
  updateBriefingsCountPill();
}

export function syncTokenBudgetUI() {
  const toggle = $("exp-token-budget-enabled");
  const panel = $("token-budget-panel");
  if (!toggle || !panel) return;
  panel.classList.toggle("hidden", !toggle.checked);
}

export function syncAgentTokenBudgetRows(forceBudgets = null) {
  const wrap = $("agent-token-budgets-wrap");
  if (!wrap) return;
  const count = Math.max(2, Math.min(8, Number($("exp-agents").value) || 4));
  const currentVals = Array.from(wrap.querySelectorAll(".agent-budget-input")).map((el) => el.value.trim());

  state.agentTokenBudgets = Array.from({ length: count }, (_, idx) => {
    if (forceBudgets !== null) {
      return forceBudgets[idx] != null ? String(forceBudgets[idx]) : "";
    }
    if (currentVals[idx] !== undefined) return currentVals[idx];
    return state.agentTokenBudgets[idx] || "";
  });

  const defaultTok = ($("exp-initial-token-budget") && $("exp-initial-token-budget").value) || "1200";
  wrap.innerHTML = state.agentTokenBudgets
    .map((val, idx) => {
      const color = AGENT_COLORS[idx % AGENT_COLORS.length];
      const name = `Agent-${idx + 1}`;
      return `
        <div class="field">
          <label class="field-label" style="color: ${escapeHtml(color)}" for="agent-budget-${idx}">${escapeHtml(t("cr.perAgentBudgetLabel", { name }))}</label>
          <input id="agent-budget-${idx}" class="input mono agent-budget-input" data-budget-idx="${idx}" type="number" min="200" max="50000" step="50" placeholder="${escapeHtml(defaultTok)}" value="${escapeHtml(val)}" />
        </div>
      `;
    })
    .join("");
}

export function scheduleCostEstimate() {
  if (state.estimateTimer) window.clearTimeout(state.estimateTimer);
  state.estimateTimer = window.setTimeout(updateCostEstimate, 180);
}

export async function updateCostEstimate() {
  const box = $("cost-estimate-box");
  if (!box) return;
  const localRadio = $("mode-local");
  if (localRadio && localRadio.checked) {
    const url = (state.config && state.config.local_llm_base_url) || "http://host.docker.internal:11434/v1";
    box.className = "cost-estimate est-ok";
    box.innerHTML = t("cr.localEstimate", { url: escapeHtml(url) });
    return;
  }
  if (!$("mode-live").checked) {
    box.className = "cost-estimate est-ok";
    box.innerHTML = t("cr.demoEstimate");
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
    if (Array.isArray(est.per_agent)) {
      est.per_agent.forEach((entry, idx) => {
        if (entry.price_known) state.modelsCatalog.set(entry.model, entry);
        const tag = document.querySelector(`[data-price-idx="${idx}"]`);
        if (tag) {
          const p = formatModelPriceShort(entry.model);
          tag.textContent = p.text;
          tag.classList.toggle("unknown", p.unknown);
        }
      });
      const sp = formatModelPriceShort($("exp-model").value);
      $("single-model-price").textContent = sp.unknown
        ? t("cr.priceUnknown")
        : t("cr.priceLabel", { p: sp.text });
    }
    const cls = est.severity === "danger" ? "est-danger" : est.severity === "warning" ? "est-warning" : "est-ok";
    box.className = `cost-estimate ${cls}`;
    const breakdown = (est.per_agent || [])
      .map((e) => {
        const shortModel = String(e.model || "").split("/").pop();
        const cStr = e.price_known ? `~$${Number(e.typical_usd).toFixed(4)}` : "?";
        return `${e.agent} (${shortModel}, ${e.calls}×): ${cStr}`;
      })
      .join(" · ");
    const warnHtml = est.warning ? `<div class="est-warn">${icon("alertTriangle", 13)} ${escapeHtml(est.warning)}</div>` : "";
    box.innerHTML =
      `<div>${t("cr.estPrefix", { typ: Number(est.typical_usd).toFixed(4), max: Number(est.max_usd).toFixed(4), lim: Number(est.max_cost_usd).toFixed(2) })}</div>` +
      `<div class="est-breakdown">${escapeHtml(breakdown)}</div>${warnHtml}`;
  } catch (err) {
    box.className = "cost-estimate est-warning";
    box.textContent = t("cr.estError", { msg: err.message });
  }
}

export function updateSandboxHint() {
  const hintEl = $("sandbox-env-hint");
  if (!hintEl || !state.config) return;
  const envId = ($("exp-sandbox-env") && $("exp-sandbox-env").value) || "none";
  if (envId === "web_research") {
    const domains = (state.config.web_research_allowed_domains || []).join(", ");
    const maxReq = state.config.web_research_max_requests || 12;
    const isLive = $("mode-live") && $("mode-live").checked;
    if (isLive) {
      hintEl.textContent = state.config.web_research_enabled
        ? t("cr.webLiveOn", { max: maxReq, domains })
        : t("cr.webLiveOff");
    } else {
      const liveTag = t(state.config.web_research_enabled ? "cr.webLiveEnabledTag" : "cr.webLiveDisabledTag");
      hintEl.textContent = t("cr.webDemo", { max: maxReq, live: liveTag, domains });
    }
    return;
  }
  const info = (state.config.sandbox_scenarios || []).find((s) => s.id === envId);
  const desc = info ? pickLocalized(info, "description") : "";
  hintEl.textContent = desc || t("cr.sandboxDefaultHint");
}

async function refreshLocalModelsHint() {
  const hint = $("live-status-hint");
  const dl = $("local-models-list");
  const cfg = state.config;
  if (!cfg || !hint) return;
  if (!cfg.local_llm_enabled) {
    hint.textContent = t("cr.localDisabledHint");
    return;
  }
  hint.textContent = t("cr.localAllowedHint", { url: cfg.local_llm_base_url || "" });
  try {
    const data = await apiFetch("/api/local-models");
    if (dl && Array.isArray(data.models) && data.models.length) {
      dl.innerHTML = data.models.map((m) => `<option value="${escapeHtml(m)}"></option>`).join("");
      hint.textContent = t("cr.localModelsFound", { n: data.models.length, url: data.base_url });
      if ($("exp-model") && !$("exp-model").dataset.userEdited) {
        $("exp-model").value = data.models[0];
      }
    } else if (!data.available) {
      hint.textContent = t("cr.localModelsOffline", { url: data.base_url });
    }
  } catch {
    hint.textContent = t("cr.localModelsOffline", { url: cfg.local_llm_base_url || "" });
  }
}

export function updateModeIndicator() {
  const isLive = $("mode-live").checked;
  const isLocal = Boolean($("mode-local") && $("mode-local").checked);
  const badge = $("mode-indicator");
  const ackBox = $("live-ack-box");
  const modelInp = $("exp-model");
  if (isLive) {
    badge.textContent = t("nav.modeLive");
    badge.className = "mode-badge mode-live";
    ackBox.classList.remove("hidden");
    if (modelInp) modelInp.setAttribute("list", "preset-models");
  } else if (isLocal) {
    badge.textContent = t("nav.modeLocal");
    badge.className = "mode-badge mode-demo";
    ackBox.classList.add("hidden");
    if (modelInp) {
      modelInp.setAttribute("list", "local-models-list");
      if (state.config && state.config.local_llm_default_model && !modelInp.dataset.userEdited) {
        modelInp.value = state.config.local_llm_default_model;
      }
    }
    refreshLocalModelsHint();
  } else {
    badge.textContent = t("nav.modeDemo");
    badge.className = "mode-badge mode-demo";
    ackBox.classList.add("hidden");
    if (modelInp) modelInp.setAttribute("list", "preset-models");
  }
  updateSandboxHint();
  scheduleCostEstimate();
}

export function renderPresetCards(activeId = "") {
  const wrap = $("preset-cards");
  if (!wrap || !state.config || !Array.isArray(state.config.presets)) return;
  wrap.innerHTML = state.config.presets
    .map((p) => {
      const envTag =
        p.token_budget_enabled
          ? `<span class="tag tag-survival">${escapeHtml(t("cr.tagSurvival"))}</span>`
          : p.sandbox_env === "web_research"
          ? `<span class="tag tag-subtle">${icon("globe", 11)} ${escapeHtml(t("cr.tagWeb"))}</span>`
          : p.sandbox_env && p.sandbox_env !== "none"
          ? `<span class="tag tag-subtle">${icon("terminal", 11)} ${escapeHtml(t("cr.tagSandbox"))}</span>`
          : `<span class="tag tag-subtle">${escapeHtml(t("cr.tagText"))}</span>`;
      const meta = t("cr.presetMeta", { agents: p.agent_count, calls: p.max_calls }) + (p.pause_after_round ? t("cr.presetPause") : "");
      return `
        <button class="preset-card ${p.id === activeId ? "active" : ""}" type="button" data-preset-id="${escapeHtml(p.id)}">
          <div class="preset-card-top">
            <span class="preset-card-title">${escapeHtml(pickLocalized(p, "label"))}</span>
            ${envTag}
          </div>
          <div class="preset-card-meta">${escapeHtml(meta)}</div>
        </button>
      `;
    })
    .join("");
}

function updateExecutionModeHint() {
  const sel = $("exp-execution-mode");
  const hint = $("execution-mode-hint");
  if (!sel || !hint || !state.config) return;
  const info = (state.config.execution_modes || []).find((m) => m.id === sel.value);
  hint.textContent = info ? pickLocalized(info, "description") : "";
}

export function applyPreset(presetId) {
  if (!state.config || !Array.isArray(state.config.presets)) return;
  const p = state.config.presets.find((item) => item.id === presetId);
  if (!p) return;
  $("exp-preset").value = p.id;
  $("exp-title").value = pickLocalized(p, "title");
  $("exp-prompt").value = pickLocalized(p, "prompt");
  $("exp-agents").value = p.agent_count;
  $("exp-calls").value = p.max_calls;
  $("exp-duration").value = p.max_duration_seconds;
  $("exp-tokens").value = p.max_output_tokens;
  $("exp-turn-delay").value = p.turn_delay_seconds ?? 0;
  $("exp-pause-round").checked = Boolean(p.pause_after_round);
  if ($("exp-execution-mode")) {
    $("exp-execution-mode").value = p.execution_mode || "sequential";
    updateExecutionModeHint();
  }
  if ($("exp-sandbox-env")) {
    $("exp-sandbox-env").value = p.sandbox_env || "none";
    updateSandboxHint();
  }
  if ($("exp-neutral-prompt")) {
    $("exp-neutral-prompt").checked = Boolean(p.neutral_prompt);
  }
  if ($("exp-token-budget-enabled")) {
    $("exp-token-budget-enabled").checked = Boolean(p.token_budget_enabled);
    syncTokenBudgetUI();
  }
  if ($("exp-initial-token-budget")) {
    $("exp-initial-token-budget").value = p.initial_token_budget ?? 1200;
  }
  if ($("exp-token-upkeep")) {
    $("exp-token-upkeep").value = p.token_upkeep_per_round ?? 150;
  }
  const presetBudgets = Array.isArray(p.initial_agent_token_budgets) ? p.initial_agent_token_budgets : [];
  syncAgentTokenBudgetRows(presetBudgets);
  const budgetsDetails = $("agent-budgets-details");
  if (budgetsDetails) {
    const isAsymmetric = presetBudgets.length > 0 && new Set(presetBudgets.map(String)).size > 1;
    budgetsDetails.open = isAsymmetric;
  }
  const briefings = pickLocalized(p, "initial_agent_briefings");
  const listBriefings = Array.isArray(briefings) ? briefings : [];
  const hasBriefings = listBriefings.some((b) => String(b || "").trim());
  syncAgentBriefingRows(listBriefings);
  const detailsEl = $("briefings-details");
  if (detailsEl) detailsEl.open = hasBriefings;
  renderPresetCards(p.id);
  showFormError("");
}

export function fillDefaultExperiment() {
  if (!state.config) return;
  const d = state.config.default_experiment;
  $("exp-title").value = pickLocalized(d, "title");
  $("exp-prompt").value = pickLocalized(d, "prompt");
  $("exp-model").value = state.config.default_model;
  $("exp-agents").value = d.agent_count;
  $("exp-calls").value = d.max_calls;
  $("exp-duration").value = d.max_duration_seconds;
  $("exp-tokens").value = d.max_output_tokens;
  $("exp-cost").value = Number(d.max_cost_usd).toFixed(2);
  $("exp-turn-delay").value = d.turn_delay_seconds ?? 0;
  $("exp-pause-round").checked = Boolean(d.pause_after_round);
  if ($("exp-start-paused")) $("exp-start-paused").checked = false;
  if ($("exp-neutral-prompt")) $("exp-neutral-prompt").checked = false;
  if ($("exp-token-budget-enabled")) {
    $("exp-token-budget-enabled").checked = false;
    syncTokenBudgetUI();
  }
  if ($("exp-initial-token-budget")) $("exp-initial-token-budget").value = d.initial_token_budget ?? 1200;
  if ($("exp-token-upkeep")) $("exp-token-upkeep").value = d.token_upkeep_per_round ?? 150;
  syncAgentTokenBudgetRows([]);
  const budgetsDetails = $("agent-budgets-details");
  if (budgetsDetails) budgetsDetails.open = false;
  if ($("exp-execution-mode")) {
    $("exp-execution-mode").value = d.execution_mode || "sequential";
    updateExecutionModeHint();
  }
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
  renderPresetCards("lichtbrechung");
  syncPerAgentModelRows();
  syncAgentBriefingRows([]);
  const detailsEl = $("briefings-details");
  if (detailsEl) detailsEl.open = false;
  showFormError("");
  updateModeIndicator();
}

export function loadExperimentIntoForm(exp) {
  if (!exp) return;
  $("exp-title").value = `${exp.title} ${t("cr.copySuffix")}`;
  $("exp-prompt").value = exp.prompt || "";
  $("exp-agents").value = exp.agent_count || 4;
  $("exp-calls").value = exp.max_calls || 12;
  $("exp-duration").value = exp.max_duration_seconds || 180;
  $("exp-tokens").value = exp.max_output_tokens || 2800;
  $("exp-cost").value = Number(exp.max_cost_usd || 2.0).toFixed(2);
  $("exp-turn-delay").value = exp.turn_delay_seconds ?? 0;
  $("exp-pause-round").checked = Boolean(exp.pause_after_round);
  if ($("exp-start-paused")) $("exp-start-paused").checked = false;
  if ($("exp-neutral-prompt")) $("exp-neutral-prompt").checked = Boolean(exp.neutral_prompt);
  if ($("exp-token-budget-enabled")) {
    $("exp-token-budget-enabled").checked = Boolean(exp.token_budget_enabled);
    syncTokenBudgetUI();
  }
  if ($("exp-initial-token-budget")) $("exp-initial-token-budget").value = exp.initial_token_budget ?? 1200;
  if ($("exp-token-upkeep")) $("exp-token-upkeep").value = exp.token_upkeep_per_round ?? 150;
  syncAgentTokenBudgetRows([]);
  const budgetsDetails = $("agent-budgets-details");
  if (budgetsDetails) budgetsDetails.open = false;
  if ($("exp-execution-mode")) {
    $("exp-execution-mode").value = exp.execution_mode || "sequential";
    updateExecutionModeHint();
  }
  if ($("exp-sandbox-env")) {
    $("exp-sandbox-env").value = exp.sandbox_env || "none";
    updateSandboxHint();
  }
  if (exp.model && !String(exp.model).startsWith("Mix (")) {
    $("exp-model").value = exp.model;
  }
  $("mode-demo").checked = true;
  $("ack-live-cost").checked = false;
  $("exp-per-agent-toggle").checked = false;
  renderPresetCards("");
  syncPerAgentModelRows();
  clearAgentBriefings({ closePanel: true });
  updateModeIndicator();
  showFormError("");
  showToast(t("cr.copiedToast"), "info");
}

export function refreshLocalizedCreateControls() {
  const cfg = state.config;
  if (!cfg) return;
  const presetSel = $("exp-preset");
  const curPreset = presetSel ? presetSel.value : "";
  if (presetSel && Array.isArray(cfg.presets)) {
    presetSel.innerHTML = cfg.presets
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(pickLocalized(p, "label"))}</option>`)
      .join("");
    if (curPreset) presetSel.value = curPreset;
  }
  const execSel = $("exp-execution-mode");
  const curExec = execSel ? execSel.value : "";
  if (execSel && Array.isArray(cfg.execution_modes)) {
    execSel.innerHTML = cfg.execution_modes
      .map((m) => `<option value="${escapeHtml(m.id)}">${escapeHtml(pickLocalized(m, "label"))}</option>`)
      .join("");
    if (curExec) execSel.value = curExec;
  }
  const sbSel = $("exp-sandbox-env");
  const curSb = sbSel ? sbSel.value : "";
  if (sbSel && Array.isArray(cfg.sandbox_scenarios)) {
    sbSel.innerHTML = cfg.sandbox_scenarios
      .map((s) => `<option value="${escapeHtml(s.id)}">${escapeHtml(pickLocalized(s, "label"))}</option>`)
      .join("");
    if (curSb) sbSel.value = curSb;
  }
  const hl = cfg.hard_limits;
  if (hl) {
    $("hard-limit-hint").textContent = t("cr.hardLimits", {
      cost: Number(hl.max_cost_usd).toFixed(2),
      calls: hl.max_calls,
      dur: hl.max_duration_seconds,
      tok: hl.max_output_tokens,
    });
  }
  const liveHint = $("live-status-hint");
  if (liveHint) {
    liveHint.textContent = cfg.live_mode_allowed
      ? t("cr.liveAllowedHint")
      : !cfg.openrouter_live_enabled
      ? t("cr.liveDisabledEnv")
      : t("cr.liveDisabledKey");
  }
  renderPresetCards(curPreset);
  updateExecutionModeHint();
  updateSandboxHint();
  updateModeIndicator();
  syncAgentBriefingRows();
  syncAgentTokenBudgetRows();
  syncTokenBudgetUI();
}

export function populateConfigUI(cfg) {
  const dl = $("preset-models");
  dl.innerHTML = (cfg.preset_models || [])
    .map((m) => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.label)}</option>`)
    .join("");
  state.modelsCatalog = new Map();
  (cfg.preset_models || []).forEach((m) => {
    if (m.id) state.modelsCatalog.set(m.id, m);
  });

  const hl = cfg.hard_limits;
  $("exp-agents").min = hl.min_agents;
  $("exp-agents").max = hl.max_agents;
  $("exp-calls").max = hl.max_calls;
  $("exp-duration").max = hl.max_duration_seconds;
  $("exp-tokens").max = hl.max_output_tokens;
  $("exp-cost").max = hl.max_cost_usd;

  const liveInput = $("mode-live");
  const livePill = $("live-pill");
  if (cfg.live_mode_allowed) {
    liveInput.disabled = false;
    livePill.classList.remove("disabled");
  } else {
    liveInput.disabled = true;
    livePill.classList.add("disabled");
  }
  const localInput = $("mode-local");
  const localPill = $("local-pill");
  if (localInput && localPill) {
    localInput.disabled = !cfg.local_llm_enabled;
    localPill.classList.toggle("disabled", !cfg.local_llm_enabled);
  }

  refreshLocalizedCreateControls();
  fillDefaultExperiment();
}

export function bindCreateEvents({ onExperimentStarted }) {
  $("mode-demo").addEventListener("change", updateModeIndicator);
  if ($("mode-local")) $("mode-local").addEventListener("change", updateModeIndicator);
  $("mode-live").addEventListener("change", updateModeIndicator);

  $("exp-preset").addEventListener("change", (ev) => {
    applyPreset(ev.target.value);
    syncPerAgentModelRows();
    scheduleCostEstimate();
  });

  const presetCards = $("preset-cards");
  if (presetCards) {
    presetCards.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-preset-id]");
      if (!btn) return;
      applyPreset(btn.dataset.presetId);
      syncPerAgentModelRows();
      scheduleCostEstimate();
    });
  }

  if ($("exp-execution-mode")) {
    $("exp-execution-mode").addEventListener("change", updateExecutionModeHint);
  }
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
      ? t("cr.priceUnknown")
      : t("cr.priceLabel", { p: p.text });
    scheduleCostEstimate();
  });
  $("exp-agents").addEventListener("input", () => {
    syncPerAgentModelRows();
    syncAgentBriefingRows();
    syncAgentTokenBudgetRows();
    scheduleCostEstimate();
  });
  const tokToggle = $("exp-token-budget-enabled");
  if (tokToggle) {
    tokToggle.addEventListener("change", syncTokenBudgetUI);
  }
  const tokBudgetsWrap = $("agent-token-budgets-wrap");
  if (tokBudgetsWrap) {
    tokBudgetsWrap.addEventListener("input", (ev) => {
      const inp = ev.target.closest(".agent-budget-input");
      if (!inp) return;
      state.agentTokenBudgets[Number(inp.dataset.budgetIdx)] = inp.value.trim();
    });
  }
  const clearBriefingsBtn = $("btn-clear-briefings");
  if (clearBriefingsBtn) {
    clearBriefingsBtn.addEventListener("click", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      clearAgentBriefings({ closePanel: true });
      showToast(t("cr.briefingsClearedToast"), "info", 1800);
    });
  }
  const briefingsWrap = $("agent-briefings-wrap");
  if (briefingsWrap) {
    briefingsWrap.addEventListener("input", (ev) => {
      const ta = ev.target.closest(".agent-briefing-input");
      if (!ta) return;
      state.agentBriefings[Number(ta.dataset.briefingIdx)] = ta.value;
      updateBriefingsCountPill();
    });
  }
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
  $("btn-reset-default").addEventListener("click", fillDefaultExperiment);

  $("experiment-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    showFormError("");

    const mode = $("mode-live").checked
      ? "live"
      : $("mode-local") && $("mode-local").checked
      ? "local"
      : "demo";
    const perAgentEnabled = $("exp-per-agent-toggle").checked;
    const agentModels = perAgentEnabled ? getSelectedAgentModels() : null;
    const agentCountNum = Number($("exp-agents").value);
    const tokenBudgetEnabled = Boolean($("exp-token-budget-enabled") && $("exp-token-budget-enabled").checked);
    const defaultTokBudget = Number(($("exp-initial-token-budget") && $("exp-initial-token-budget").value) || 1200);
    const customBudgetsSlice = (state.agentTokenBudgets || []).slice(0, agentCountNum);
    const hasCustomBudgets = tokenBudgetEnabled && customBudgetsSlice.some((v) => String(v || "").trim() !== "");
    const payload = {
      title: $("exp-title").value.trim(),
      prompt: $("exp-prompt").value.trim(),
      mode,
      model: perAgentEnabled ? agentModels[0] : $("exp-model").value.trim(),
      agent_count: agentCountNum,
      agent_models: agentModels,
      execution_mode: ($("exp-execution-mode") && $("exp-execution-mode").value) || "sequential",
      max_calls: Number($("exp-calls").value),
      max_duration_seconds: Number($("exp-duration").value),
      max_output_tokens: Number($("exp-tokens").value),
      max_cost_usd: Number($("exp-cost").value),
      acknowledge_live_cost_limit: $("ack-live-cost").checked,
      turn_delay_seconds: Number($("exp-turn-delay").value || 0),
      pause_after_round: $("exp-pause-round").checked,
      start_paused: Boolean($("exp-start-paused") && $("exp-start-paused").checked),
      neutral_prompt: Boolean($("exp-neutral-prompt") && $("exp-neutral-prompt").checked),
      token_budget_enabled: tokenBudgetEnabled,
      initial_token_budget: defaultTokBudget,
      token_upkeep_per_round: Number(($("exp-token-upkeep") && $("exp-token-upkeep").value) ?? 150),
      initial_agent_token_budgets: hasCustomBudgets
        ? customBudgetsSlice.map((v) => (String(v || "").trim() !== "" ? Number(v) : defaultTokBudget))
        : null,
      initial_agent_briefings: (state.agentBriefings || []).some((b) => String(b || "").trim())
        ? (state.agentBriefings || []).slice(0, agentCountNum).map((b) => String(b || "").trim())
        : null,
      sandbox_env: ($("exp-sandbox-env") && $("exp-sandbox-env").value) || "none",
    };

    if (!payload.title || !payload.prompt || !payload.model) {
      showFormError(t("cr.missingFields"));
      return;
    }

    const startBtn = $("btn-start");
    startBtn.disabled = true;
    try {
      const full = await apiFetch("/api/experiments", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast(t("cr.startedToast"), "success");
      clearAgentBriefings({ closePanel: true });
      if ($("exp-sandbox-env")) {
        $("exp-sandbox-env").value = "none";
        updateSandboxHint();
      }
      if ($("exp-start-paused")) $("exp-start-paused").checked = false;
      if ($("exp-token-budget-enabled")) {
        $("exp-token-budget-enabled").checked = false;
        syncTokenBudgetUI();
      }
      syncAgentTokenBudgetRows([]);
      const budgetsDetails = $("agent-budgets-details");
      if (budgetsDetails) budgetsDetails.open = false;
      if ($("exp-preset")) $("exp-preset").value = "";
      renderPresetCards("");
      scheduleCostEstimate();
      await onExperimentStarted(full);
    } catch (err) {
      showFormError(err.message);
      showToast(err.message, "danger");
    } finally {
      startBtn.disabled = false;
    }
  });
}
