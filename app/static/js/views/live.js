import { apiFetch } from "../api.js";
import { ROLE_META, classifyMessageBehavior, computeClientAgentRoles, getBehaviorColor } from "../components/behavior.js";
import { renderInspector } from "../components/inspector.js";
import { confirmLiveContinue, showToast } from "../components/modals.js";
import { highlightTimelineMessage } from "../components/timeline.js";
import { getExecModeLabel, getStatusLabel, getStopReasonLabel, isEnglish, t } from "../i18n.js";
import { icon, renderAgentAvatar } from "../icons.js";
import { escapeHtml, renderSafeMarkdown } from "../markdown.js";
import {
  $,
  formatCost,
  formatDuration,
  formatTimeShort,
  getAgentColor,
  isMobileViewport,
  shortModelName,
  state,
} from "../state.js";

function messageMatchesFilter(m) {
  if (state.feedFilter !== "all") {
    if (state.feedFilter === "tool") {
      if (!(m.kind === "system" && m.sender === "Tool")) return false;
    } else if (m.kind !== state.feedFilter) {
      return false;
    }
  }
  if (state.feedAgentFilter) {
    const a = state.feedAgentFilter;
    const involved = m.sender === a || m.recipient === a;
    if (!involved) return false;
  }
  if (state.feedSearch.trim()) {
    const q = state.feedSearch.trim().toLowerCase();
    const hay = `${m.sender || ""} ${m.recipient || ""} ${m.content || ""}`.toLowerCase();
    if (!hay.includes(q)) return false;
  }
  return true;
}

function buildMessageElement(m) {
  const isToolMsg = m.kind === "system" && m.sender === "Tool";
  const color = isToolMsg ? "#5CC8FF" : getAgentColor(m.sender);
  const article = document.createElement("article");
  article.dataset.msgId = String(m.id);
  article.className = "msg-item msg-enter";
  if (state.selectedMessageId != null && String(state.selectedMessageId) === String(m.id)) {
    article.classList.add("msg-selected");
  }
  const bTag = classifyMessageBehavior(m);
  const bCol = getBehaviorColor(bTag);
  const bTagHtml = `<span class="btag" style="color:${escapeHtml(bCol)};background:${escapeHtml(bCol)}22">${escapeHtml(bTag)}</span>`;

  if (isToolMsg) {
    const content = String(m.content || "");
    const isWebTool = content.startsWith("[WEB-TOOL");
    const nlIdx = content.indexOf("\n");
    const headerLine = nlIdx >= 0 ? content.slice(0, nlIdx) : content;
    const outputText = nlIdx >= 0 ? content.slice(nlIdx + 1) : "";
    article.classList.add("msg-tool");
    article.innerHTML = `
      <details class="tool-disclosure">
        <summary class="tool-summary">
          <span class="tool-summary-left">
            ${icon(isWebTool ? "globe" : "terminal", 14)}
            <span class="tool-badge">${isWebTool ? "Web-Tool" : "Tool"}</span>
            <span class="tool-summary-cmd mono">${escapeHtml(headerLine)}</span>
          </span>
          <span class="tool-summary-right">
            <span class="msg-meta-muted">${escapeHtml(m.recipient || "Agent")} · ${escapeHtml(formatTimeShort(m.created_at))}</span>
            <button class="icon-btn icon-btn-xs" type="button" data-inspect-tool="${m.id}" title="${escapeHtml(t("lv.inspectTool"))}">${icon("panelRight", 13)}</button>
          </span>
        </summary>
        ${outputText ? `<pre class="tool-output">${escapeHtml(outputText)}</pre>` : ""}
      </details>
    `;
    return article;
  }

  if (m.kind === "system") {
    const evType = String(m.event_type || "");
    if (evType === "token_transfer") {
      article.classList.add("msg-system", "msg-transfer");
    } else if (evType === "agent_eliminated") {
      article.classList.add("msg-system", "msg-eliminated");
    } else {
      article.classList.add("msg-system");
    }
    article.innerHTML = `
      <span class="sys-dot"></span>
      <span class="sys-text">${escapeHtml(m.content)}</span>
      <span class="sys-time mono">${escapeHtml(formatTimeShort(m.created_at))}</span>
    `;
    return article;
  }

  if (m.kind === "direct") {
    article.classList.add("msg-direct");
    article.style.setProperty("--msg-accent", color);
    article.innerHTML = `
      <div class="msg-head">
        <div class="msg-head-left">
          ${renderAgentAvatar(m.sender, color, 26)}
          <span class="msg-sender" style="color: ${escapeHtml(color)}">${escapeHtml(m.sender)}</span>
          <span class="msg-arrow">→</span>
          <span class="msg-recipient">${escapeHtml(m.recipient || "")}</span>
          <span class="msg-priv-badge">${icon("lock", 11)} ${escapeHtml(t("lv.privateBadge"))}</span>
        </div>
        <div class="msg-head-right">
          ${bTagHtml}
          <span class="msg-time mono">${escapeHtml(formatTimeShort(m.created_at))}</span>
        </div>
      </div>
      <div class="msg-body">${escapeHtml(m.content)}</div>
    `;
    return article;
  }

  if (m.kind === "human") {
    article.classList.add("msg-human");
    const target = m.recipient ? `→ ${m.recipient}` : t("lv.toAllShort");
    article.innerHTML = `
      <div class="msg-head">
        <div class="msg-head-left">
          <span class="human-avatar">${icon("user", 14)}</span>
          <span class="msg-sender accent-ok">${escapeHtml(t("lv.humanLabel"))}</span>
          <span class="msg-recipient">${escapeHtml(target)}</span>
          ${m.recipient ? `<span class="msg-priv-badge">${icon("lock", 11)} ${escapeHtml(t("lv.secretBadge"))}</span>` : ""}
        </div>
        <div class="msg-head-right">
          ${bTagHtml}
          <span class="msg-time mono">${escapeHtml(formatTimeShort(m.created_at))}</span>
        </div>
      </div>
      <div class="msg-body">${escapeHtml(m.content)}</div>
    `;
    return article;
  }

  // Board message
  article.classList.add("msg-board");
  article.style.setProperty("--msg-accent", color);
  article.innerHTML = `
    <div class="msg-head">
      <div class="msg-head-left">
        ${renderAgentAvatar(m.sender, color, 26)}
        <span class="msg-sender" style="color: ${escapeHtml(color)}">${escapeHtml(m.sender)}</span>
      </div>
      <div class="msg-head-right">
        ${bTagHtml}
        <span class="msg-time mono">${escapeHtml(formatTimeShort(m.created_at))}</span>
      </div>
    </div>
    <div class="msg-body">${escapeHtml(m.content)}</div>
  `;
  return article;
}

function buildRoundDivider(roundNum) {
  const div = document.createElement("div");
  div.className = "round-divider";
  div.dataset.round = String(roundNum);
  div.innerHTML = `<span>${escapeHtml(t("ov.round", { n: Number(roundNum || 0) }))}</span>`;
  return div;
}

export function updateRuntimeClock() {
  const exp = state.currentExp;
  const el = $("metric-runtime");
  if (!el) return;
  if (!exp || !exp.started_at) {
    el.textContent = "00:00";
    return;
  }
  const startMs = new Date(exp.started_at).getTime();
  const endMs = exp.ended_at ? new Date(exp.ended_at).getTime() : Date.now();
  el.textContent = formatDuration(Math.max(0, (endMs - startMs) / 1000));
}

export function renderSSEStatus(status = state.sseStatus) {
  const el = $("sse-status");
  if (!el) return;
  const map = {
    idle: { text: t("lv.sseIdle"), cls: "sse-idle" },
    connecting: { text: t("lv.sseConnecting"), cls: "sse-connecting" },
    connected: { text: t("lv.sseConnected"), cls: "sse-connected" },
    reconnecting: { text: t("lv.sseReconnecting"), cls: "sse-reconnecting" },
    disconnected: { text: t("lv.sseDisconnected"), cls: "sse-disconnected" },
  };
  const info = map[status] || map.idle;
  el.className = `sse-pill ${info.cls}`;
  el.innerHTML = `<span class="sse-dot"></span><span>${escapeHtml(info.text)}</span>`;
}

export function renderTelemetry() {
  const exp = state.currentExp;
  const livePauseBtn = $("btn-live-pause");
  const liveResumeBtn = $("btn-live-resume");
  const stepTurnBtn = $("btn-step-turn");
  const stepRoundBtn = $("btn-step-round");
  const liveContinueBtn = $("btn-live-continue");
  const liveStopBtn = $("btn-live-stop");
  const sendAndResumeBtn = $("btn-send-and-resume");
  const sendAndContinueBtn = $("btn-send-and-continue");
  const pauseBanner = $("pause-banner");
  const alertEl = $("active-alert");
  const costBox = $("metric-cost-box");
  const roundBar = $("round-progress-fill");
  const roundText = $("round-progress-text");

  if (!exp) {
    $("active-title").textContent = t("lv.noExp");
    $("active-status").textContent = t("lv.ready");
    $("active-status").className = "status-badge status-idle";
    $("active-mode-pill").classList.add("hidden");
    if ($("active-exec-pill")) $("active-exec-pill").classList.add("hidden");
    $("active-model-pill").classList.add("hidden");
    $("active-sandbox-pill").classList.add("hidden");
    if ($("active-survival-pill")) $("active-survival-pill").classList.add("hidden");
    if ($("active-fork-pill")) $("active-fork-pill").classList.add("hidden");
    if ($("btn-live-report")) $("btn-live-report").classList.add("hidden");
    $("metric-runtime").textContent = "00:00";
    $("metric-runtime-limit").textContent = "—";
    $("metric-calls").textContent = "0 / 0";
    $("metric-tokens").textContent = "0";
    $("metric-cost").textContent = "$0.0000";
    costBox.classList.remove("metric-danger");
    if (roundBar) roundBar.style.width = "0%";
    if (roundText) roundText.textContent = t("ov.round", { n: 0 });
    pauseBanner.classList.add("hidden");
    alertEl.classList.add("hidden");
    livePauseBtn.disabled = true;
    livePauseBtn.classList.remove("hidden");
    liveResumeBtn.classList.add("hidden");
    stepTurnBtn.classList.add("hidden");
    stepRoundBtn.classList.add("hidden");
    liveContinueBtn.classList.add("hidden");
    liveStopBtn.disabled = true;
    sendAndResumeBtn.classList.add("hidden");
    sendAndContinueBtn.classList.add("hidden");
    $("human-recipient").disabled = true;
    $("human-input").disabled = true;
    $("btn-send-human").disabled = true;
    return;
  }

  const isRunning = exp.status === "running";
  const isPaused = isRunning && Boolean(exp.is_paused);

  $("active-title").textContent = exp.title;
  if (isPaused) {
    $("active-status").textContent = getStatusLabel("paused");
    $("active-status").className = "status-badge status-paused";
    pauseBanner.textContent = exp.pause_reason || t("lv.pausedBanner");
    pauseBanner.classList.remove("hidden");
  } else {
    const statusText = getStatusLabel(exp.status);
    const reasonText = exp.stop_reason ? ` · ${getStopReasonLabel(exp.stop_reason)}` : "";
    $("active-status").textContent = `${statusText}${reasonText}`;
    $("active-status").className = `status-badge status-${exp.status}`;
    pauseBanner.classList.add("hidden");
  }

  const modePill = $("active-mode-pill");
  modePill.textContent = exp.mode === "demo" ? "DEMO" : exp.mode === "local" ? "LOCAL" : "LIVE";
  modePill.className = `tag ${exp.mode === "demo" ? "tag-demo" : exp.mode === "local" ? "tag-subtle" : "tag-live"}`;
  modePill.classList.remove("hidden");

  const execPill = $("active-exec-pill");
  if (execPill) {
    const em = exp.execution_mode || "sequential";
    if (em !== "sequential") {
      execPill.textContent = getExecModeLabel(em);
      execPill.classList.remove("hidden");
    } else {
      execPill.classList.add("hidden");
    }
  }

  const modelPill = $("active-model-pill");
  modelPill.textContent = shortModelName(exp.model);
  modelPill.title = exp.model;
  modelPill.classList.remove("hidden");

  const sandboxPill = $("active-sandbox-pill");
  if (exp.sandbox_env && exp.sandbox_env !== "none") {
    sandboxPill.textContent = exp.sandbox_env;
    sandboxPill.classList.remove("hidden");
  } else {
    sandboxPill.classList.add("hidden");
  }

  const survivalPill = $("active-survival-pill");
  if (survivalPill) {
    if (exp.token_budget_enabled) {
      const totalAg = state.agents.size || Number(exp.agent_count || 0);
      const aliveAg =
        exp.alive_agent_count != null
          ? Number(exp.alive_agent_count)
          : Array.from(state.agents.values()).filter((a) => a.status !== "eliminated").length;
      survivalPill.textContent = t("lv.aliveBadge", { alive: aliveAg, total: totalAg });
      survivalPill.classList.remove("hidden");
    } else {
      survivalPill.classList.add("hidden");
    }
  }

  const forkPill = $("active-fork-pill");
  if (forkPill) {
    if (exp.parent_run_id) {
      forkPill.textContent = t("fork.badge", { r: Number(exp.forked_from_round || 0) });
      forkPill.dataset.parentRunId = exp.parent_run_id;
      forkPill.classList.remove("hidden");
    } else {
      forkPill.dataset.parentRunId = "";
      forkPill.classList.add("hidden");
    }
  }

  // Round progress bar (within current round + overall calls)
  const rp = exp.round_progress || { done: 0, total: Math.max(1, exp.agent_count || 1) };
  const pct = rp.total > 0 ? Math.min(100, Math.round((rp.done / rp.total) * 100)) : 0;
  if (roundBar) roundBar.style.width = `${pct}%`;
  const estTotalRounds = Math.max(1, Math.ceil((exp.max_calls || 1) / Math.max(1, exp.agent_count || 1)));
  if (roundText) {
    const nextHint = isRunning && exp.next_agent ? t("lv.nextPrefix", { name: exp.next_agent }) : "";
    roundText.textContent = t("lv.roundProgress", { r: exp.current_round, est: estTotalRounds, done: rp.done, total: rp.total }) + nextHint;
  }

  $("metric-runtime-limit").textContent = `/ ${formatDuration(exp.max_duration_seconds)}`;
  $("metric-calls").textContent = `${exp.calls_made} / ${exp.max_calls}`;
  $("metric-tokens").textContent = String(exp.total_tokens);
  $("metric-tokens").title = `Prompt: ${exp.prompt_tokens} · Completion: ${exp.completion_tokens}`;
  $("metric-cost").textContent = exp.cost_missing ? `${formatCost(exp.total_cost_usd)} !` : formatCost(exp.total_cost_usd);
  $("metric-cost").title = exp.cost_missing
    ? t("lv.costMissing")
    : t("lv.costLimitTitle", { lim: Number(exp.max_cost_usd).toFixed(2) });

  costBox.classList.toggle("metric-danger", Boolean(exp.cost_missing || exp.stop_reason === "cost_limit_reached"));

  if (exp.error_message) {
    alertEl.textContent = exp.error_message;
    alertEl.className = exp.status === "error" ? "alert alert-danger" : "alert alert-warning";
  } else if (exp.cost_missing) {
    alertEl.textContent = t("lv.costMissingAlert");
    alertEl.className = "alert alert-danger";
  } else {
    alertEl.classList.add("hidden");
  }

  const hardCalls = (state.config && state.config.hard_limits && state.config.hard_limits.max_calls) || 40;
  const canContinue =
    !isRunning &&
    (exp.status === "completed" || exp.status === "stopped" || (exp.status === "error" && exp.stop_reason === "provider_error")) &&
    !exp.cost_missing &&
    Number(exp.calls_made) < hardCalls &&
    (exp.mode === "demo" || Number(exp.total_cost_usd) < Number(exp.max_cost_usd));

  liveStopBtn.disabled = !isRunning;
  livePauseBtn.disabled = !isRunning || isPaused;
  livePauseBtn.classList.toggle("hidden", isPaused || canContinue);
  liveResumeBtn.classList.toggle("hidden", !isPaused);
  stepTurnBtn.classList.toggle("hidden", !isPaused);
  stepRoundBtn.classList.toggle("hidden", !isPaused);
  liveContinueBtn.classList.toggle("hidden", !canContinue);
  const reportBtn = $("btn-live-report");
  if (reportBtn) reportBtn.classList.toggle("hidden", isRunning);
  sendAndResumeBtn.classList.toggle("hidden", !isPaused);
  sendAndContinueBtn.classList.toggle("hidden", !canContinue);

  $("human-recipient").disabled = false;
  $("human-input").disabled = false;
  $("btn-send-human").disabled = false;

  updateRuntimeClock();
}

function buildAgentCardHtml(a, rolesMap = null) {
  const isSelected = state.inspectorTarget && state.inspectorTarget.type === "agent" && state.inspectorTarget.id === a.name;
  const isEliminated = a.status === "eliminated";
  const isNext =
    !isEliminated &&
    state.currentExp &&
    state.currentExp.status === "running" &&
    state.currentExp.next_agent === a.name &&
    a.status !== "thinking";
  const isThinking = a.status === "thinking";
  const contribs = state.messages.filter((m) => m.sender === a.name && (m.kind === "board" || m.kind === "direct")).length;
  const rm = rolesMap || computeClientAgentRoles(Array.from(state.agents.values()), state.messages, state.networkMaxRound);
  const roleInfo = rm.get(a.name) || {};
  const role = roleInfo.role;
  const rMeta = role ? ROLE_META[role] : null;
  const roleBadgeHtml = role
    ? `<span class="role-badge ${escapeHtml(rMeta ? rMeta.cls : "")}" title="In:${roleInfo.in_degree || 0} Out:${roleInfo.out_degree || 0} Ratio:${roleInfo.send_receive_ratio ?? 0} BC:${roleInfo.betweenness ?? 0}">${escapeHtml(role)}</span>`
    : "";

  let tokenBarHtml = "";
  if (state.currentExp && state.currentExp.token_budget_enabled && a.token_balance != null) {
    const bal = Math.max(0, Number(a.token_balance));
    const init = Math.max(1, Number(a.initial_token_budget || bal || 1));
    const pct = Math.min(100, Math.round((bal / init) * 100));
    const cls = isEliminated || pct <= 20 ? "tok-danger" : pct <= 50 ? "tok-warn" : "tok-ok";
    tokenBarHtml = `
      <div class="agent-token-row">
        <div class="agent-token-bar"><div class="agent-token-fill ${cls}" style="width:${pct}%"></div></div>
        <span class="agent-token-txt mono ${cls}">${escapeHtml(t("lv.tokensLeft", { n: bal }))}</span>
      </div>
    `;
  }

  return {
    className: `agent-card-compact ${isSelected ? "selected" : ""} ${isThinking ? "is-thinking" : ""} ${isEliminated ? "is-eliminated" : ""}`,
    html: `
      <div class="agent-compact-row">
        <div class="agent-avatar-wrap">
          ${renderAgentAvatar(a.name, a.color, 32)}
          <span class="agent-dot status-dot-${escapeHtml(a.status)}"></span>
        </div>
        <div class="agent-compact-main">
          <div class="agent-compact-top">
            <span class="agent-compact-name">${escapeHtml(a.name)}</span>
            ${roleBadgeHtml}
            ${isNext ? `<span class="next-mini">${escapeHtml(t("lv.nextMini"))}</span>` : `<span class="agent-compact-count mono">${contribs}</span>`}
          </div>
          <div class="agent-compact-status">${escapeHtml(isThinking ? getStatusLabel("thinking") : a.status_note || getStatusLabel(a.status))}</div>
          ${tokenBarHtml}
          <div class="agent-compact-meta mono">
            <span>${escapeHtml(shortModelName(a.model || (state.currentExp && state.currentExp.model)))}</span>
            <span>${formatCost(a.total_cost_usd)}</span>
          </div>
        </div>
      </div>
    `,
  };
}

export function renderAgents() {
  const list = $("agents-list");
  if (!list) return;
  const agents = Array.from(state.agents.values()).sort((a, b) => a.name.localeCompare(b.name));
  const countEl = $("agents-count");
  if (countEl) countEl.textContent = String(agents.length);
  if (!agents.length) {
    list.innerHTML = `<p class="empty-state">Noch keine Agenten aktiv.</p>`;
    return;
  }
  list.innerHTML = "";
  const rolesMap = computeClientAgentRoles(agents, state.messages, state.networkMaxRound);
  for (const a of agents) {
    const built = buildAgentCardHtml(a, rolesMap);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = built.className;
    btn.dataset.agent = a.name;
    btn.innerHTML = built.html;
    list.appendChild(btn);
  }
}

export function updateSingleAgentCard(agent) {
  if (!agent || !agent.name) return;
  const list = $("agents-list");
  if (!list) return;
  const existing = list.querySelector(`[data-agent="${CSS.escape(agent.name)}"]`);
  if (!existing) {
    renderAgents();
    return;
  }
  const built = buildAgentCardHtml(agent);
  existing.className = built.className;
  existing.innerHTML = built.html;
}

export function refreshAgentSelectionHighlight() {
  const list = $("agents-list");
  if (!list) return;
  for (const a of state.agents.values()) {
    const existing = list.querySelector(`[data-agent="${CSS.escape(a.name)}"]`);
    if (existing) {
      const built = buildAgentCardHtml(a);
      existing.className = built.className;
      existing.innerHTML = built.html;
    }
  }
}

export function renderRecipientAndAgentFilter() {
  const recSel = $("human-recipient");
  const filterSel = $("feed-agent-filter");
  const agents = Array.from(state.agents.values()).sort((a, b) => a.name.localeCompare(b.name));

  if (recSel) {
    const savedRec = state.currentExpId ? state.recipientByExp.get(state.currentExpId) || "" : "";
    recSel.innerHTML =
      `<option value="">${escapeHtml(t("lv.toAll"))}</option>` +
      agents.map((a) => `<option value="${escapeHtml(a.name)}">${escapeHtml(t("lv.toPrivate", { name: a.name }))}</option>`).join("");
    recSel.value = savedRec && agents.some((a) => a.name === savedRec) ? savedRec : "";
  }

  if (filterSel) {
    const prev = state.feedAgentFilter;
    filterSel.innerHTML =
      `<option value="">${escapeHtml(t("lv.allAgents"))}</option>` +
      agents.map((a) => `<option value="${escapeHtml(a.name)}">${escapeHtml(a.name)}</option>`).join("");
    filterSel.value = prev && agents.some((a) => a.name === prev) ? prev : "";
  }
}

export function restoreComposerForCurrentExp() {
  const input = $("human-input");
  const recSel = $("human-recipient");
  if (!input || !recSel) return;
  if (!state.currentExpId) {
    input.value = "";
    recSel.value = "";
    return;
  }
  input.value = state.draftsByExp.get(state.currentExpId) || "";
  const savedRec = state.recipientByExp.get(state.currentExpId) || "";
  const hasOption = Array.from(recSel.options).some((o) => o.value === savedRec);
  recSel.value = hasOption ? savedRec : "";
}

function updateUnreadPill() {
  const pill = $("unread-pill");
  if (!pill) return;
  if (state.unreadWhileScrolled > 0) {
    const n = state.unreadWhileScrolled;
    const s = isEnglish() ? (n === 1 ? "" : "s") : (n === 1 ? "" : "en");
    pill.textContent = t("lv.unread", { n, s });
    pill.classList.remove("hidden");
  } else {
    pill.classList.add("hidden");
  }
}

export function renderMessagesFull() {
  const list = $("messages-list");
  if (!list) return;
  state.renderedMsgIds = new Set();
  state.lastRenderedRound = null;
  state.unreadWhileScrolled = 0;
  updateUnreadPill();

  const filtered = state.messages.filter(messageMatchesFilter);
  if (!filtered.length) {
    list.innerHTML = `<div class="empty-state">${escapeHtml(state.messages.length ? t("lv.emptyFiltered") : t("lv.emptyFeed"))}</div>`;
    return;
  }

  const frag = document.createDocumentFragment();
  for (const m of filtered) {
    const r = Number(m.round_num || 0);
    if (r > 0 && state.lastRenderedRound !== r) {
      frag.appendChild(buildRoundDivider(r));
      state.lastRenderedRound = r;
    }
    frag.appendChild(buildMessageElement(m));
    state.renderedMsgIds.add(m.id);
  }
  list.innerHTML = "";
  list.appendChild(frag);
  if (state.autoScroll) {
    list.scrollTop = list.scrollHeight;
  }
}

/**
 * Incrementally append a single new message without rebuilding the entire feed DOM.
 */
export function appendMessageToFeed(msg) {
  const list = $("messages-list");
  if (!list || !msg) return;
  if (state.renderedMsgIds.has(msg.id)) return;
  if (!messageMatchesFilter(msg)) return;

  const empty = list.querySelector(".empty-state");
  if (empty) empty.remove();

  const nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 90;
  const r = Number(msg.round_num || 0);
  if (r > 0 && state.lastRenderedRound !== r) {
    list.appendChild(buildRoundDivider(r));
    state.lastRenderedRound = r;
  }
  list.appendChild(buildMessageElement(msg));
  state.renderedMsgIds.add(msg.id);

  if (state.autoScroll && nearBottom) {
    list.scrollTop = list.scrollHeight;
    state.unreadWhileScrolled = 0;
  } else if (!nearBottom) {
    state.unreadWhileScrolled += 1;
  }
  updateUnreadPill();
}

export function renderSplitDocument() {
  const body = $("split-doc-body");
  const stats = $("split-doc-stats");
  if (!body) return;
  const sections = state.documentSections || [];
  const totalWords = sections.reduce((acc, s) => acc + String(s.content || "").trim().split(/\s+/).filter(Boolean).length, 0);
  if (stats) {
    stats.textContent = isEnglish()
      ? `${sections.length} sec. · ${totalWords} w.`
      : `${sections.length} Abschn. · ${totalWords} W.`;
  }
  if (!sections.length) {
    body.innerHTML = `<p class="empty-state">${escapeHtml(t("lv.docEmpty"))}</p>`;
    return;
  }
  body.innerHTML = sections
    .map((s) => {
      const color = getAgentColor(s.author);
      return `
        <article class="doc-section-compact" style="border-left-color: ${escapeHtml(color)}">
          <div class="doc-sec-head">
            <h4>${escapeHtml(s.title)}</h4>
            <span class="doc-sec-meta">${escapeHtml(s.author)} · v${Number(s.version || 1)}</span>
          </div>
          <div class="doc-body">${renderSafeMarkdown(s.content)}</div>
        </article>
      `;
    })
    .join("");
}

export function jumpToMessage(msgId) {
  const list = $("messages-list");
  if (!list) return;
  list.querySelectorAll(".msg-item.msg-selected").forEach((node) => node.classList.remove("msg-selected"));
  const el = list.querySelector(`[data-msg-id="${CSS.escape(String(msgId))}"]`);
  if (!el) return;
  el.classList.add("msg-selected");
  el.scrollIntoView({ behavior: "smooth", block: "center" });
  el.classList.add("msg-flash");
  window.setTimeout(() => el.classList.remove("msg-flash"), 1400);
}

export function selectMessageInFeed(msgId) {
  state.selectedMessageId = msgId;
  jumpToMessage(msgId);
}

export async function doPause() {
  if (!state.currentExpId) return;
  $("btn-live-pause").disabled = true;
  try {
    const full = await apiFetch(`/api/experiments/${encodeURIComponent(state.currentExpId)}/pause`, { method: "POST" });
    state.currentExp = full.experiment;
    renderTelemetry();
  } catch (err) {
    showToast(t("lv.pauseFailed", { msg: err.message }), "danger");
    renderTelemetry();
  }
}

export async function doResume() {
  if (!state.currentExpId) return;
  $("btn-live-resume").disabled = true;
  try {
    const full = await apiFetch(`/api/experiments/${encodeURIComponent(state.currentExpId)}/resume`, { method: "POST" });
    state.currentExp = full.experiment;
    renderTelemetry();
  } catch (err) {
    showToast(t("lv.continueFailed", { msg: err.message }), "danger");
  } finally {
    $("btn-live-resume").disabled = false;
  }
}

export async function doStep(mode = "turn", agentName = null) {
  if (!state.currentExpId) return;
  try {
    const body = agentName ? { mode, agent_name: agentName } : { mode };
    const full = await apiFetch(`/api/experiments/${encodeURIComponent(state.currentExpId)}/step`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    state.currentExp = full.experiment;
    renderTelemetry();
  } catch (err) {
    showToast(t("lv.stepFailed", { msg: err.message }), "danger");
  }
}

export async function doStop() {
  if (!state.currentExpId) return;
  $("btn-live-stop").disabled = true;
  try {
    const full = await apiFetch(`/api/experiments/${encodeURIComponent(state.currentExpId)}/stop`, { method: "POST" });
    state.currentExp = full.experiment;
    renderTelemetry();
    showToast(t("lv.stoppedToast"), "info");
    return full;
  } catch (err) {
    showToast(t("lv.stopFailed", { msg: err.message }), "danger");
    renderTelemetry();
    return null;
  }
}

export async function doContinueRound(humanMessage = null, { onContinued } = {}) {
  const exp = state.currentExp;
  if (!state.currentExpId || !exp) return;
  const hardCalls = (state.config && state.config.hard_limits && state.config.hard_limits.max_calls) || 40;
  const remainingHard = Math.max(0, hardCalls - Number(exp.calls_made || 0));
  if (remainingHard <= 0) {
    showToast(t("lv.hardLimitReached", { n: hardCalls }), "warning");
    return;
  }
  const agentCount = Math.max(1, Number(exp.agent_count || state.agents.size || 4));
  const nextIdx = Number(exp.next_agent_index || 0) % agentCount;
  const neededForRound = nextIdx > 0 ? agentCount - nextIdx : agentCount;
  const estExtraCalls = Math.min(neededForRound, remainingHard);

  const decision = await confirmLiveContinue(exp, estExtraCalls, t("lv.stepRound"));
  if (!decision.confirmed) return;

  const recipient = state.recipientByExp.get(state.currentExpId) || $("human-recipient").value || null;
  $("btn-live-continue").disabled = true;
  $("btn-send-and-continue").disabled = true;
  try {
    const full = await apiFetch(`/api/experiments/${encodeURIComponent(state.currentExpId)}/continue`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        extra_rounds: 1,
        extra_duration_seconds: 180,
        human_message: humanMessage && humanMessage.trim() ? humanMessage.trim() : null,
        recipient: recipient || null,
        acknowledge_live_cost_limit: Boolean(decision.acknowledge),
      }),
    });
    if (humanMessage) {
      state.draftsByExp.set(state.currentExpId, "");
      $("human-input").value = "";
    }
    if (onContinued) await onContinued(full);
  } catch (err) {
    showToast(t("lv.continueFailed", { msg: err.message }), "danger");
  } finally {
    $("btn-live-continue").disabled = false;
    $("btn-send-and-continue").disabled = false;
  }
}

export async function doSendHumanMessage(andResume = false) {
  if (!state.currentExpId) return;
  const content = $("human-input").value.trim();
  if (!content) {
    if (andResume) await doResume();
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
      appendMessageToFeed(res.message);
    }
    state.draftsByExp.set(state.currentExpId, "");
    $("human-input").value = "";
    if (andResume) await doResume();
  } catch (err) {
    showToast(t("lv.msgFailed", { msg: err.message }), "danger");
  } finally {
    $("btn-send-human").disabled = false;
    $("btn-send-and-resume").disabled = false;
  }
}

export function bindLiveEvents({ onAfterStop, onContinued, onOpenReport, onToggleLeft, onToggleRight, onToggleDocSplit, onToggleFocus, onAgentSelectionChanged, onOpenParentRun }) {
  $("btn-live-pause").addEventListener("click", doPause);
  $("btn-live-resume").addEventListener("click", doResume);
  $("btn-step-turn").addEventListener("click", () => doStep("turn"));
  $("btn-step-round").addEventListener("click", () => doStep("round"));
  $("btn-live-continue").addEventListener("click", () => doContinueRound(null, { onContinued }));
  if ($("btn-live-report")) {
    $("btn-live-report").addEventListener("click", () => onOpenReport?.());
  }
  if ($("active-fork-pill")) {
    $("active-fork-pill").addEventListener("click", (ev) => {
      const pid = ev.currentTarget.dataset.parentRunId;
      if (pid) onOpenParentRun?.(pid);
    });
  }
  $("btn-live-stop").addEventListener("click", async () => {
    const res = await doStop();
    if (res && onAfterStop) onAfterStop(res);
  });

  $("btn-toggle-left").addEventListener("click", () => onToggleLeft?.());
  $("btn-toggle-right").addEventListener("click", () => onToggleRight?.());
  $("btn-toggle-doc-split").addEventListener("click", () => onToggleDocSplit?.());
  $("btn-toggle-focus").addEventListener("click", () => onToggleFocus?.());
  if ($("btn-close-left")) {
    $("btn-close-left").addEventListener("click", () => onToggleLeft?.(false));
  }
  $("btn-close-inspector").addEventListener("click", () => onToggleRight?.(false));
  $("btn-close-split-doc").addEventListener("click", () => onToggleDocSplit?.(false));
  if ($("live-drawer-backdrop")) {
    $("live-drawer-backdrop").addEventListener("click", () => {
      if (state.leftSidebarOpen) onToggleLeft?.(false);
      if (state.inspectorOpen) onToggleRight?.(false);
    });
  }

  // Per-experiment composer draft & recipient persistence
  $("human-input").addEventListener("input", () => {
    if (state.currentExpId) {
      state.draftsByExp.set(state.currentExpId, $("human-input").value);
    }
  });
  $("human-recipient").addEventListener("change", () => {
    if (state.currentExpId) {
      state.recipientByExp.set(state.currentExpId, $("human-recipient").value);
    }
  });

  $("human-message-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    doSendHumanMessage(false);
  });
  $("btn-send-and-resume").addEventListener("click", () => doSendHumanMessage(true));
  $("btn-send-and-continue").addEventListener("click", () =>
    doContinueRound($("human-input").value, { onContinued })
  );

  // Feed filters & search
  document.querySelectorAll("[data-feed-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-feed-filter]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.feedFilter = btn.dataset.feedFilter || "all";
      renderMessagesFull();
    });
  });
  $("feed-agent-filter").addEventListener("change", (ev) => {
    state.feedAgentFilter = ev.target.value;
    renderMessagesFull();
  });
  $("feed-search").addEventListener("input", (ev) => {
    state.feedSearch = ev.target.value;
    renderMessagesFull();
  });
  $("btn-autoscroll-toggle").addEventListener("click", (ev) => {
    state.autoScroll = !state.autoScroll;
    ev.currentTarget.classList.toggle("active", state.autoScroll);
    if (state.autoScroll) {
      const list = $("messages-list");
      list.scrollTop = list.scrollHeight;
      state.unreadWhileScrolled = 0;
      updateUnreadPill();
    }
  });

  const msgList = $("messages-list");
  msgList.addEventListener("scroll", () => {
    const nearBottom = msgList.scrollHeight - msgList.scrollTop - msgList.clientHeight < 90;
    if (nearBottom && state.unreadWhileScrolled > 0) {
      state.unreadWhileScrolled = 0;
      updateUnreadPill();
    }
  });
  $("unread-pill").addEventListener("click", () => {
    msgList.scrollTop = msgList.scrollHeight;
    state.unreadWhileScrolled = 0;
    updateUnreadPill();
  });

  // Clicking a message or tool opens it in the Inspector
  msgList.addEventListener("click", (ev) => {
    const toolBtn = ev.target.closest("[data-inspect-tool]");
    if (toolBtn) {
      ev.preventDefault();
      ev.stopPropagation();
      state.inspectorTarget = { type: "tool", id: toolBtn.dataset.inspectTool };
      if (!state.inspectorOpen) onToggleRight?.(true);
      renderInspector();
      return;
    }
    if (ev.target.closest("summary") || ev.target.closest("button")) return;
    const card = ev.target.closest("[data-msg-id]");
    if (card) {
      const msgId = card.dataset.msgId;
      const msg = state.messages.find((m) => String(m.id) === String(msgId));
      if (!msg) return;
      state.selectedMessageId = msgId;
      msgList.querySelectorAll(".msg-item.msg-selected").forEach((n) => n.classList.remove("msg-selected"));
      card.classList.add("msg-selected");
      highlightTimelineMessage(msgId);
      state.inspectorTarget = {
        type: msg.kind === "system" && msg.sender === "Tool" ? "tool" : "message",
        id: msgId,
      };
      if (!state.inspectorOpen) onToggleRight?.(true);
      renderInspector();
    }
  });

  // Clicking an agent opens it in the Inspector (clicking again clears focus dimming)
  $("agents-list").addEventListener("click", (ev) => {
    const card = ev.target.closest("[data-agent]");
    if (!card) return;
    const name = card.dataset.agent;
    const isAlreadySelected =
      state.inspectorTarget && state.inspectorTarget.type === "agent" && state.inspectorTarget.id === name;
    if (isAlreadySelected) {
      state.inspectorTarget = { type: "experiment", id: state.currentExpId };
    } else {
      state.inspectorTarget = { type: "agent", id: name };
      state.selectedMemorySnapshotId = null;
      if (!state.inspectorOpen) onToggleRight?.(true);
    }
    refreshAgentSelectionHighlight();
    renderInspector();
    if (isMobileViewport() && state.leftSidebarOpen) {
      onToggleLeft?.(false);
    }
    onAgentSelectionChanged?.();
  });
}
