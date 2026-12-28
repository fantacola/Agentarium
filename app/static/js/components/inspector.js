import { getStatusLabel, t } from "../i18n.js";
import { icon, renderAgentAvatar } from "../icons.js";
import { copyToClipboard, escapeHtml } from "../markdown.js";
import { $, STATUS_LABELS, formatCost, formatTime, shortModelName, state } from "../state.js";
import { openContextModal } from "./modals.js";

function renderExperimentInspector() {
  const exp = state.currentExp;
  if (!exp) {
    return `<div class="inspector-empty">${icon("info", 24)}<p>Wähle einen Agenten, eine Nachricht oder einen Werkzeugaufruf aus, um Details zu inspizieren.</p></div>`;
  }
  const sandboxLabel = exp.sandbox_env && exp.sandbox_env !== "none" ? exp.sandbox_env : "Aus (nur Text)";
  return `
    <div class="inspector-section">
      <div class="inspector-kicker">Experiment</div>
      <h3 class="inspector-title">${escapeHtml(exp.title)}</h3>
      <p class="inspector-prompt">${escapeHtml(exp.prompt)}</p>
    </div>
    <div class="inspector-section">
      <div class="inspector-kicker">Parameter &amp; Limits</div>
      <dl class="inspector-dl">
        <div><dt>Modus</dt><dd>${exp.mode === "demo" ? "Offline-Demo" : "Live (OpenRouter)"}</dd></div>
        <div><dt>Modell</dt><dd class="mono">${escapeHtml(exp.model)}</dd></div>
        <div><dt>Agenten</dt><dd class="mono">${exp.agent_count}</dd></div>
        <div><dt>Max. Aufrufe</dt><dd class="mono">${exp.calls_made} / ${exp.max_calls}</dd></div>
        <div><dt>Budget</dt><dd class="mono">${formatCost(exp.total_cost_usd)} / $${Number(exp.max_cost_usd).toFixed(2)}</dd></div>
        <div><dt>Umgebung</dt><dd>${escapeHtml(sandboxLabel)}</dd></div>
      </dl>
    </div>
    <div class="inspector-hint">Tipp: Klicke links auf einen Agenten für sein Arbeitsgedächtnis oder auf eine Nachricht im Verlauf für Details.</div>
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
    (m) => m.kind === "system" && m.sender === "System" && String(m.content || "").startsWith(agentName) && String(m.content || "").includes("Dokument")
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

  const isNext = state.currentExp && state.currentExp.status === "running" && state.currentExp.next_agent === agentName;
  const isPausedRun = Boolean(state.currentExp && state.currentExp.status === "running" && state.currentExp.is_paused);
  const recentHtml = recent.length
    ? recent
        .map((m) => {
          const isTool = m.kind === "system" && m.sender === "Tool";
          const kind = isTool ? "Tool" : m.kind === "direct" ? `→ ${m.recipient}` : "Brett";
          const preview = String(m.content || "").replace(/\s+/g, " ").slice(0, 96);
          return `
            <button class="inspector-activity-item" type="button" data-jump-msg="${m.id}">
              <div class="activity-meta"><span class="mono">R${m.round_num}</span> · ${escapeHtml(kind)}</div>
              <div class="activity-preview">${escapeHtml(preview)}${preview.length >= 96 ? "…" : ""}</div>
            </button>
          `;
        })
        .join("")
    : `<p class="muted-text">Noch keine Aktionen.</p>`;

  return `
    <div class="inspector-head-card">
      ${renderAgentAvatar(agent.name, agent.color, 40)}
      <div class="inspector-head-meta">
        <div class="inspector-name-row">
          <h3>${escapeHtml(agent.name)}</h3>
          <span class="status-badge status-${escapeHtml(agent.status)}">${escapeHtml(STATUS_LABELS[agent.status] || agent.status)}</span>
        </div>
        <div class="inspector-model mono" title="${escapeHtml(agent.model || "")}">${escapeHtml(shortModelName(agent.model || (state.currentExp && state.currentExp.model)))}</div>
        ${isNext ? `<span class="next-pill">Als Nächstes dran</span>` : ""}
      </div>
    </div>

    <div class="inspector-stats-grid">
      <div class="mini-stat"><span class="mini-stat-label">Züge</span><span class="mini-stat-val mono">${agent.turns_completed}</span></div>
      <div class="mini-stat"><span class="mini-stat-label">Brett</span><span class="mini-stat-val mono">${boardCount}</span></div>
      <div class="mini-stat"><span class="mini-stat-label">Privat</span><span class="mini-stat-val mono">${dmCount}</span></div>
      <div class="mini-stat"><span class="mini-stat-label">Dokument</span><span class="mini-stat-val mono">${docCount}</span></div>
    </div>

    <div class="inspector-section">
      <div class="inspector-kicker">${escapeHtml(t("ins.focus"))}</div>
      <div class="inspector-focus">${escapeHtml(agent.status_note || "—")}</div>
      ${isPausedRun ? `<button class="btn btn-primary btn-sm mt-2" type="button" data-step-agent="${escapeHtml(agent.name)}">${icon("stepForward", 13)} ${escapeHtml(t("ins.runAgent"))}</button>` : ""}
    </div>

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
      <div class="inspector-kicker">Letzte Aktionen</div>
      <div class="inspector-activity-list">${recentHtml}</div>
    </div>

    <div class="inspector-section">
      <div class="inspector-kicker">Modell &amp; Verbrauch</div>
      <dl class="inspector-dl">
        <div><dt>Modell-ID</dt><dd class="mono break-all">${escapeHtml(agent.model || "—")}</dd></div>
        <div><dt>Tokens In / Out</dt><dd class="mono">${agent.prompt_tokens} / ${agent.completion_tokens}</dd></div>
        <div><dt>Kosten</dt><dd class="mono">${formatCost(agent.total_cost_usd)}</dd></div>
      </dl>
    </div>
  `;
}

function renderEdgeInspector(edgeData) {
  if (!edgeData) return renderExperimentInspector();
  const kindLabels = {
    direct: "Direktnachrichten (Privat)",
    board: "Nachrichtenbrett (Öffentlich)",
    document: "Dokumentbeiträge",
    human: "Menschliche Eingriffe",
    tool: "Werkzeugaufrufe",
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
    : `<p class="muted-text">Keine Nachrichten für diese Verbindung.</p>`;

  return `
    <div class="inspector-section">
      <div class="inspector-kicker">Gemessene Verbindung</div>
      <h3 class="inspector-title">${escapeHtml(edgeData.source)} → ${escapeHtml(edgeData.target)}</h3>
      <div class="inspector-meta-line">${escapeHtml(kindLabels[edgeData.kind] || edgeData.kind)} · <strong>${edgeData.count}×</strong></div>
    </div>
    <div class="inspector-hint">Reine Messgröße aus dem Nachrichtenprotokoll (keine KI-Interpretation wie Vertrauen oder Einfluss).</div>
    <div class="inspector-section">
      <div class="inspector-kicker">Nachrichten (${msgs.length})</div>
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
          <span class="inspector-kicker">Werkzeugaufruf · Runde ${msg.round_num}</span>
          <button class="icon-btn icon-btn-sm" type="button" data-copy-msg="${msg.id}" title="Ausgabe kopieren">${icon("copy", 13)}</button>
        </div>
        <div class="inspector-focus mono">${escapeHtml(msg.recipient || "Agent")} · ${escapeHtml(formatTime(msg.created_at))}</div>
      </div>
      <div class="inspector-section">
        <div class="inspector-kicker">Befehl / Anfrage</div>
        <pre class="inspector-notes">${escapeHtml(cmd)}</pre>
      </div>
      <div class="inspector-section">
        <div class="inspector-kicker">Ergebnis</div>
        <pre class="inspector-notes inspector-tool-out">${escapeHtml(out || "(keine Ausgabe)")}</pre>
      </div>
    `;
  }

  const kindLabel =
    msg.kind === "direct"
      ? `Direktnachricht → ${msg.recipient}`
      : msg.kind === "human"
      ? msg.recipient
        ? `Geheim: Mensch → ${msg.recipient}`
        : "Mensch → Alle"
      : msg.kind === "system"
      ? "Systemmeldung"
      : "Nachrichtenbrett";

  const canReply = msg.sender && msg.sender !== "System" && msg.sender !== "Tool" && msg.sender !== "Mensch" && state.agents.has(msg.sender);

  return `
    <div class="inspector-section">
      <div class="inspector-kicker-row">
        <span class="inspector-kicker">Nachricht · #${msg.id}</span>
        <button class="icon-btn icon-btn-sm" type="button" data-copy-msg="${msg.id}" title="Nachricht kopieren">${icon("copy", 13)}</button>
      </div>
      <h3 class="inspector-title">${escapeHtml(msg.sender)}</h3>
      <div class="inspector-meta-line">${escapeHtml(kindLabel)} · Runde ${msg.round_num} · ${escapeHtml(formatTime(msg.created_at))}</div>
    </div>
    <div class="inspector-section">
      <div class="inspector-msg-body">${escapeHtml(msg.content)}</div>
    </div>
    <div class="inspector-actions">
      <button class="btn btn-secondary btn-sm" type="button" data-quote-msg="${msg.id}">${icon("quote", 13)} Zitieren</button>
      ${canReply ? `<button class="btn btn-secondary btn-sm" type="button" data-reply-agent="${escapeHtml(msg.sender)}">${icon("reply", 13)} Privat antworten</button>` : ""}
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
