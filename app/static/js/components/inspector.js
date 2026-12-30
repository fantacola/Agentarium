import { getStatusLabel, t } from "../i18n.js";
import { icon, renderAgentAvatar } from "../icons.js";
import { copyToClipboard, escapeHtml } from "../markdown.js";
import { $, STATUS_LABELS, formatCost, formatTime, shortModelName, state } from "../state.js";
import { ROLE_META, classifyMessageBehavior, computeClientAgentRoles, getBehaviorColor } from "./behavior.js";
import { openContextModal } from "./modals.js";

function renderExperimentInspector() {
  const exp = state.currentExp;
  if (!exp) {
    return `<div class="inspector-empty">${icon("info", 24)}<p>${escapeHtml(t("ins.empty"))}</p></div>`;
  }
  const sandboxLabel = exp.sandbox_env && exp.sandbox_env !== "none" ? exp.sandbox_env : t("ins.envOff");
  const modeLabel =
    exp.mode === "demo" ? t("ins.modeDemo") : exp.mode === "local" ? t("ins.modeLocal") : t("ins.modeLive");
  return `
    <div class="inspector-section">
      <div class="inspector-kicker">${escapeHtml(t("ins.experiment"))}</div>
      <h3 class="inspector-title">${escapeHtml(exp.title)}</h3>
      <p class="inspector-prompt">${escapeHtml(exp.prompt)}</p>
    </div>
    <div class="inspector-section">
      <div class="inspector-kicker">${escapeHtml(t("ins.params"))}</div>
      <dl class="inspector-dl">
        <div><dt>${escapeHtml(t("ins.mode"))}</dt><dd>${escapeHtml(modeLabel)}</dd></div>
        <div><dt>${escapeHtml(t("ins.model"))}</dt><dd class="mono">${escapeHtml(exp.model)}</dd></div>
        <div><dt>${escapeHtml(t("ins.agents"))}</dt><dd class="mono">${exp.agent_count}</dd></div>
        <div><dt>${escapeHtml(t("ins.maxCalls"))}</dt><dd class="mono">${exp.calls_made} / ${exp.max_calls}</dd></div>
        <div><dt>${escapeHtml(t("ins.budget"))}</dt><dd class="mono">${formatCost(exp.total_cost_usd)} / $${Number(exp.max_cost_usd).toFixed(2)}</dd></div>
        <div><dt>${escapeHtml(t("ins.env"))}</dt><dd>${escapeHtml(sandboxLabel)}</dd></div>
        ${
          exp.token_budget_enabled
            ? `<div><dt>${escapeHtml(t("ins.tokenEconomy"))}</dt><dd class="mono">${Number(exp.initial_token_budget || 0)} tok · −${Number(exp.token_upkeep_per_round || 0)}/turn</dd></div>`
            : ""
        }
      </dl>
    </div>
    <div class="inspector-hint">${escapeHtml(t("ins.tip"))}</div>
  `;
}

function renderMemoryDiffHtml(snap) {
  if (!snap || !snap.diff) {
    return `<p class="muted-text">${escapeHtml(t("ins.diffNone"))}</p>`;
  }
  const added = Array.isArray(snap.diff.added) ? snap.diff.added : [];
  const removed = Array.isArray(snap.diff.removed) ? snap.diff.removed : [];
  if (!added.length && !removed.length) {
    return `<div class="diff-empty">${escapeHtml(t("ins.diffUnchanged"))}</div>`;
  }
  const lines = [
    ...added.map((line) => `<div class="diff-line diff-add">+ ${escapeHtml(line)}</div>`),
    ...removed.map((line) => `<div class="diff-line diff-rem">− ${escapeHtml(line)}</div>`),
  ];
  return `<div class="diff-box">${lines.join("")}</div>`;
}

function renderAgentInspector(agentName) {
  const agent = state.agents.get(agentName);
  if (!agent) return renderExperimentInspector();

  const boardCount = state.messages.filter((m) => m.sender === agentName && m.kind === "board").length;
  const dmCount = state.messages.filter((m) => m.sender === agentName && m.kind === "direct").length;
  const docCount = state.messages.filter(
    (m) =>
      ((m.event_type === "doc_update" || m.event_type === "doc_delete") && m.recipient === agentName) ||
      (m.kind === "system" && m.sender === "System" && String(m.content || "").startsWith(agentName) && String(m.content || "").includes("Dokument"))
  ).length;
  const recent = state.messages
    .filter((m) => m.sender === agentName || (m.kind === "system" && m.sender === "Tool" && m.recipient === agentName))
    .slice(-5)
    .reverse();

  const snaps = (state.memorySnapshots || []).filter((s) => s.agent_name === agentName);
  const latestSnap = snaps.length ? snaps[snaps.length - 1] : null;
  const selectedSnap =
    (state.selectedMemorySnapshotId != null && snaps.find((s) => s.id === state.selectedMemorySnapshotId)) ||
    latestSnap;
  const viewingHistorical = Boolean(selectedSnap && latestSnap && selectedSnap.id !== latestSnap.id);

  const displayedNotes = selectedSnap ? selectedSnap.working_notes_after : agent.working_notes;
  const diffLabel = selectedSnap
    ? t("ins.diffTitle", { r: selectedSnap.round_num, t: selectedSnap.turn_num })
    : t("ins.diffDefault");

  const historyListHtml =
    state.memoryHistoryOpen && snaps.length
      ? `<div class="memory-timeline-list">${snaps
          .slice()
          .reverse()
          .map((s) => {
            const addN = (s.diff && s.diff.added ? s.diff.added.length : 0);
            const remN = (s.diff && s.diff.removed ? s.diff.removed.length : 0);
            const isActive = selectedSnap && s.id === selectedSnap.id;
            return `
              <button class="memory-timeline-item ${isActive ? "active" : ""}" type="button" data-select-snap="${s.id}">
                <span class="mono">R${s.round_num} · Z${s.turn_num}</span>
                <span class="mem-diff-badges">
                  ${addN ? `<span class="badge-add mono">+${addN}</span>` : ""}
                  ${remN ? `<span class="badge-rem mono">−${remN}</span>` : ""}
                  ${!addN && !remN ? `<span class="muted-text">=</span>` : ""}
                </span>
              </button>
            `;
          })
          .join("")}</div>`
      : "";

  const rolesMap = computeClientAgentRoles(Array.from(state.agents.values()), state.messages, state.networkMaxRound);
  const roleInfo = rolesMap.get(agentName) || {};
  const role = roleInfo.role;
  const roleMeta = role ? ROLE_META[role] : null;
  const roleHtml = role
    ? `<span class="role-badge ${escapeHtml(roleMeta ? roleMeta.cls : "")}">${escapeHtml(role)}</span>`
    : "";
  const isNext =
    agent.status !== "eliminated" &&
    state.currentExp &&
    state.currentExp.status === "running" &&
    state.currentExp.next_agent === agentName;
  const isPausedRun = Boolean(
    agent.status !== "eliminated" &&
    state.currentExp &&
    state.currentExp.status === "running" &&
    state.currentExp.is_paused
  );
  const tokenSectionHtml =
    agent.token_balance != null
      ? (() => {
          const bal = Math.max(0, Number(agent.token_balance));
          const init = Math.max(1, Number(agent.initial_token_budget || bal || 1));
          const pct = Math.min(100, Math.round((bal / init) * 100));
          const cls = agent.status === "eliminated" || pct <= 20 ? "tok-danger" : pct <= 50 ? "tok-warn" : "tok-ok";
          return `
            <div class="inspector-section">
              <div class="inspector-kicker">${escapeHtml(t("ins.tokenEconomy"))}</div>
              <div class="agent-token-row">
                <div class="agent-token-bar"><div class="agent-token-fill ${cls}" style="width:${pct}%"></div></div>
                <span class="agent-token-txt mono ${cls}">${bal} / ${init}</span>
              </div>
              <dl class="inspector-dl mt-2">
                <div><dt>${escapeHtml(t("ins.tokensRemaining"))}</dt><dd class="mono">${bal}</dd></div>
                <div><dt>${escapeHtml(t("ins.tokensSentRecv"))}</dt><dd class="mono">${Number(agent.tokens_sent || 0)} / ${Number(agent.tokens_received || 0)}</dd></div>
                ${
                  agent.eliminated_round != null
                    ? `<div><dt>${escapeHtml(t("ins.eliminatedRound"))}</dt><dd class="mono">R${agent.eliminated_round}</dd></div>`
                    : ""
                }
              </dl>
            </div>
          `;
        })()
      : "";
  const recentHtml = recent.length
    ? recent
        .map((m) => {
          const isTool = m.kind === "system" && m.sender === "Tool";
          const kind = isTool ? "Tool" : m.kind === "direct" ? `→ ${m.recipient}` : t("ins.board");
          const preview = String(m.content || "").replace(/\s+/g, " ").slice(0, 96);
          return `
            <button class="inspector-activity-item" type="button" data-jump-msg="${m.id}">
              <div class="activity-meta"><span class="mono">R${m.round_num}</span> · ${escapeHtml(kind)}</div>
              <div class="activity-preview">${escapeHtml(preview)}${preview.length >= 96 ? "…" : ""}</div>
            </button>
          `;
        })
        .join("")
    : `<p class="muted-text">${escapeHtml(t("ins.noActions"))}</p>`;

  return `
    <div class="inspector-head-card">
      ${renderAgentAvatar(agent.name, agent.color, 40)}
      <div class="inspector-head-meta">
        <div class="inspector-name-row">
          <h3>${escapeHtml(agent.name)}</h3>
          <span class="status-badge status-${escapeHtml(agent.status)}">${escapeHtml(getStatusLabel(agent.status))}</span>
          ${roleHtml}
        </div>
        <div class="inspector-model mono" title="${escapeHtml(agent.model || "")}">${escapeHtml(shortModelName(agent.model || (state.currentExp && state.currentExp.model)))}</div>
        ${isNext ? `<span class="next-pill">${escapeHtml(t("ins.nextUp"))}</span>` : ""}
      </div>
    </div>

    <div class="inspector-stats-grid">
      <div class="mini-stat"><span class="mini-stat-label">${escapeHtml(t("ins.turns"))}</span><span class="mini-stat-val mono">${agent.turns_completed}</span></div>
      <div class="mini-stat"><span class="mini-stat-label">${escapeHtml(t("ins.board"))}</span><span class="mini-stat-val mono">${boardCount}</span></div>
      <div class="mini-stat"><span class="mini-stat-label">${escapeHtml(t("ins.private"))}</span><span class="mini-stat-val mono">${dmCount}</span></div>
      <div class="mini-stat"><span class="mini-stat-label">${escapeHtml(t("ins.document"))}</span><span class="mini-stat-val mono">${docCount}</span></div>
    </div>
    ${
      roleInfo.total_activity > 0
        ? `<div class="inspector-role-row mono">
             <span>In: <strong>${roleInfo.in_degree || 0}</strong></span>
             <span>Out: <strong>${roleInfo.out_degree || 0}</strong></span>
             <span>Ratio: <strong>${roleInfo.send_receive_ratio ?? 0}</strong></span>
             <span>BC: <strong>${roleInfo.betweenness ?? 0}</strong></span>
           </div>`
        : ""
    }

    <div class="inspector-section">
      <div class="inspector-kicker">${escapeHtml(t("ins.focus"))}</div>
      <div class="inspector-focus">${escapeHtml(agent.status_note || "—")}</div>
      ${isPausedRun ? `<button class="btn btn-primary btn-sm mt-2" type="button" data-step-agent="${escapeHtml(agent.name)}">${icon("stepForward", 13)} ${escapeHtml(t("ins.runAgent"))}</button>` : ""}
    </div>

    ${tokenSectionHtml}

    <div class="inspector-section">
      <div class="inspector-kicker-row">
        <span class="inspector-kicker">${escapeHtml(viewingHistorical ? t("ins.memoryHist", { r: selectedSnap.round_num, t: selectedSnap.turn_num }) : t("ins.memoryCur"))}</span>
        <div class="kicker-actions">
          ${viewingHistorical ? `<button class="btn-link" type="button" data-reset-snap>${escapeHtml(t("ins.backCurrent"))}</button>` : ""}
          ${displayedNotes ? `<button class="icon-btn icon-btn-sm" type="button" data-copy-notes="${escapeHtml(agent.name)}" title="Copy notes">${icon("copy", 13)}</button>` : ""}
        </div>
      </div>
      <pre class="inspector-notes">${escapeHtml(displayedNotes || t("ins.memoryEmpty"))}</pre>
    </div>

    <div class="inspector-section">
      <div class="inspector-kicker">${escapeHtml(diffLabel)}</div>
      ${renderMemoryDiffHtml(selectedSnap)}
      <div class="inspector-actions mt-2">
        <button class="btn btn-secondary btn-sm ${state.memoryHistoryOpen ? "active" : ""}" type="button" data-toggle-mem-history ${snaps.length ? "" : "disabled"}>
          ${icon("history", 13)} ${escapeHtml(t("ins.history", { n: snaps.length }))}
        </button>
        <button class="btn btn-secondary btn-sm" type="button" data-open-context="${selectedSnap ? selectedSnap.id : ""}" ${selectedSnap ? "" : "disabled"}>
          ${icon("eye", 13)} ${escapeHtml(t("ins.showContext"))}
        </button>
      </div>
      ${historyListHtml}
    </div>

    <div class="inspector-section">
      <div class="inspector-kicker">${escapeHtml(t("ins.recent"))}</div>
      <div class="inspector-activity-list">${recentHtml}</div>
    </div>

    <div class="inspector-section">
      <div class="inspector-kicker">${escapeHtml(t("ins.usage"))}</div>
      <dl class="inspector-dl">
        <div><dt>${escapeHtml(t("ins.modelId"))}</dt><dd class="mono break-all">${escapeHtml(agent.model || "—")}</dd></div>
        <div><dt>${escapeHtml(t("ins.tokens"))}</dt><dd class="mono">${agent.prompt_tokens} / ${agent.completion_tokens}</dd></div>
        <div><dt>${escapeHtml(t("ins.cost"))}</dt><dd class="mono">${formatCost(agent.total_cost_usd)}</dd></div>
      </dl>
    </div>
  `;
}

function renderEdgeInspector(edgeData) {
  if (!edgeData) return renderExperimentInspector();
  const kindLabels = {
    direct: t("ins.edgeDirect"),
    transfer: t("ins.edgeTransfer"),
    board: t("ins.edgeBoard"),
    document: t("ins.edgeDoc"),
    human: t("ins.edgeHuman"),
    tool: t("ins.edgeTool"),
  };
  const msgIds = new Set(edgeData.messageIds || []);
  const msgs = state.messages.filter((m) => msgIds.has(m.id)).slice().reverse();
  const listHtml = msgs.length
    ? msgs
        .map((m) => {
          const preview = String(m.content || "").replace(/\s+/g, " ").slice(0, 110);
          return `
            <button class="inspector-activity-item" type="button" data-jump-msg="${m.id}">
              <div class="activity-meta"><span class="mono">R${m.round_num}</span> · ${escapeHtml(formatTime(m.created_at))}</div>
              <div class="activity-preview">${escapeHtml(preview)}${preview.length >= 110 ? "…" : ""}</div>
            </button>
          `;
        })
        .join("")
    : `<p class="muted-text">${escapeHtml(t("ins.noEdgeMsgs"))}</p>`;

  return `
    <div class="inspector-section">
      <div class="inspector-kicker">${escapeHtml(t("ins.measuredEdge"))}</div>
      <h3 class="inspector-title">${escapeHtml(edgeData.source)} → ${escapeHtml(edgeData.target)}</h3>
      <div class="inspector-meta-line">${escapeHtml(kindLabels[edgeData.kind] || edgeData.kind)} · <strong>${edgeData.count}×</strong></div>
    </div>
    <div class="inspector-hint">${escapeHtml(t("ins.edgeDisclaimer"))}</div>
    <div class="inspector-section">
      <div class="inspector-kicker">${escapeHtml(t("ins.messages", { n: msgs.length }))}</div>
      <div class="inspector-activity-list">${listHtml}</div>
    </div>
  `;
}

function renderMessageInspector(msgId, isToolMode = false) {
  const msg = state.messages.find((m) => String(m.id) === String(msgId));
  if (!msg) return renderExperimentInspector();

  const isTool = isToolMode || (msg.kind === "system" && msg.sender === "Tool");
  if (isTool) {
    const content = String(msg.content || "");
    const nl = content.indexOf("\n");
    const cmd = nl >= 0 ? content.slice(0, nl) : content;
    const out = nl >= 0 ? content.slice(nl + 1) : "";
    return `
      <div class="inspector-section">
        <div class="inspector-kicker-row">
          <span class="inspector-kicker">${escapeHtml(t("ins.toolHeader", { r: msg.round_num }))}</span>
          <button class="icon-btn icon-btn-sm" type="button" data-copy-msg="${msg.id}" title="${escapeHtml(t("ins.copyOut"))}">${icon("copy", 13)}</button>
        </div>
        <div class="inspector-focus mono">${escapeHtml(msg.recipient || "Agent")} · ${escapeHtml(formatTime(msg.created_at))}</div>
      </div>
      <div class="inspector-section">
        <div class="inspector-kicker">${escapeHtml(t("ins.command"))}</div>
        <pre class="inspector-notes">${escapeHtml(cmd)}</pre>
      </div>
      <div class="inspector-section">
        <div class="inspector-kicker">${escapeHtml(t("ins.output"))}</div>
        <pre class="inspector-notes inspector-tool-out">${escapeHtml(out || t("ins.noOutput"))}</pre>
      </div>
    `;
  }

  const kindLabel =
    msg.kind === "direct"
      ? t("ins.kindDirect", { r: msg.recipient })
      : msg.kind === "human"
      ? msg.recipient
        ? t("ins.kindHumanPriv", { r: msg.recipient })
        : t("ins.kindHumanAll")
      : msg.kind === "system"
      ? t("ins.kindSystem")
      : t("ins.kindBoard");

  const canReply = msg.sender && msg.sender !== "System" && msg.sender !== "Tool" && msg.sender !== "Mensch" && msg.sender !== "Human" && state.agents.has(msg.sender);
  const bTag = classifyMessageBehavior(msg);
  const bCol = getBehaviorColor(bTag);

  return `
    <div class="inspector-section">
      <div class="inspector-kicker-row">
        <span class="inspector-kicker">${escapeHtml(t("ins.msgHeader", { id: msg.id }))}</span>
        <button class="icon-btn icon-btn-sm" type="button" data-copy-msg="${msg.id}" title="${escapeHtml(t("ins.copyMsg"))}">${icon("copy", 13)}</button>
      </div>
      <h3 class="inspector-title">${escapeHtml(msg.sender)}</h3>
      <div class="inspector-meta-line">${escapeHtml(kindLabel)} · R${msg.round_num} · ${escapeHtml(formatTime(msg.created_at))} <span class="btag" style="color:${escapeHtml(bCol)};background:${escapeHtml(bCol)}22;margin-left:4px">${escapeHtml(bTag)}</span></div>
    </div>
    <div class="inspector-section">
      <div class="inspector-msg-body">${escapeHtml(msg.content)}</div>
    </div>
    <div class="inspector-actions">
      <button class="btn btn-secondary btn-sm" type="button" data-quote-msg="${msg.id}">${icon("quote", 13)} ${escapeHtml(t("ins.quote"))}</button>
      ${canReply ? `<button class="btn btn-secondary btn-sm" type="button" data-reply-agent="${escapeHtml(msg.sender)}">${icon("reply", 13)} ${escapeHtml(t("ins.replyPriv"))}</button>` : ""}
    </div>
  `;
}

export function renderInspector() {
  const body = $("inspector-body");
  const titleEl = $("inspector-header-title");
  if (!body) return;

  const target = state.inspectorTarget;
  let html = "";
  let title = "Inspektor";

  if (!target || target.type === "experiment") {
    html = renderExperimentInspector();
    title = t("ins.details");
  } else if (target.type === "agent") {
    html = renderAgentInspector(target.id);
    title = target.id;
  } else if (target.type === "tool") {
    html = renderMessageInspector(target.id, true);
    title = t("ins.toolTitle");
  } else if (target.type === "message") {
    html = renderMessageInspector(target.id, false);
    title = t("ins.msgTitle");
  } else if (target.type === "edge") {
    html = renderEdgeInspector(target.data);
    title = t("ins.edgeTitle");
  }

  if (titleEl) titleEl.textContent = title;
  body.innerHTML = html;
}

export function bindInspectorEvents({ onQuoteMessage, onReplyToAgent, onJumpToMessage, onStepAgent }) {
  const body = $("inspector-body");
  if (!body) return;
  body.addEventListener("click", (ev) => {
    const stepAgentBtn = ev.target.closest("[data-step-agent]");
    if (stepAgentBtn && onStepAgent) {
      onStepAgent(stepAgentBtn.dataset.stepAgent);
      return;
    }
    const toggleHist = ev.target.closest("[data-toggle-mem-history]");
    if (toggleHist) {
      state.memoryHistoryOpen = !state.memoryHistoryOpen;
      renderInspector();
      return;
    }
    const selSnap = ev.target.closest("[data-select-snap]");
    if (selSnap) {
      state.selectedMemorySnapshotId = Number(selSnap.dataset.selectSnap);
      renderInspector();
      return;
    }
    const resetSnap = ev.target.closest("[data-reset-snap]");
    if (resetSnap) {
      state.selectedMemorySnapshotId = null;
      renderInspector();
      return;
    }
    const ctxBtn = ev.target.closest("[data-open-context]");
    if (ctxBtn && ctxBtn.dataset.openContext && state.currentExpId) {
      openContextModal(state.currentExpId, Number(ctxBtn.dataset.openContext));
      return;
    }
    const copyNotesBtn = ev.target.closest("[data-copy-notes]");
    if (copyNotesBtn) {
      const ag = state.agents.get(copyNotesBtn.dataset.copyNotes);
      if (ag && ag.working_notes) copyToClipboard(ag.working_notes, copyNotesBtn);
      return;
    }
    const copyMsgBtn = ev.target.closest("[data-copy-msg]");
    if (copyMsgBtn) {
      const msg = state.messages.find((m) => String(m.id) === String(copyMsgBtn.dataset.copyMsg));
      if (msg) copyToClipboard(msg.content || "", copyMsgBtn);
      return;
    }
    const quoteBtn = ev.target.closest("[data-quote-msg]");
    if (quoteBtn) {
      const msg = state.messages.find((m) => String(m.id) === String(quoteBtn.dataset.quoteMsg));
      if (msg && onQuoteMessage) onQuoteMessage(msg);
      return;
    }
    const replyBtn = ev.target.closest("[data-reply-agent]");
    if (replyBtn && onReplyToAgent) {
      onReplyToAgent(replyBtn.dataset.replyAgent);
      return;
    }
    const jumpBtn = ev.target.closest("[data-jump-msg]");
    if (jumpBtn && onJumpToMessage) {
      onJumpToMessage(jumpBtn.dataset.jumpMsg);
    }
  });
}
