import { t } from "../i18n.js";
import { icon, renderAgentAvatar } from "../icons.js";
import { escapeHtml } from "../markdown.js";
import { $, state } from "../state.js";
import {
  BEHAVIOR_META,
  ROLE_META,
  classifyMessageBehavior,
  computeClientAgentRoles,
  getBehaviorColor,
  summarizeMessageLabel,
} from "./behavior.js";

let onSelectMessageCb = null;
let onSelectAgentCb = null;
let onSelectMemoryCb = null;
let onClearFocusCb = null;
let onForkRoundCb = null;

function isNoisyRoundHeader(msg) {
  if (!msg || msg.kind !== "system") return false;
  const ev = String(msg.event_type || "");
  if (ev) return false;
  const c = String(msg.content || "");
  return /^Round\s+\d+\s*·\s*Order/i.test(c) || /^Experiment started\b/i.test(c);
}

function getLaneCenterPct(idx, count) {
  return ((idx + 0.5) / Math.max(1, count)) * 100;
}

function renderRoundFilterOptions(maxRoundAvailable) {
  const sel = $("network-round-filter");
  if (!sel) return;
  const current = state.networkMaxRound != null ? String(state.networkMaxRound) : "";
  let opts = `<option value="">${escapeHtml(t("net.allRounds"))}</option>`;
  for (let r = 1; r <= maxRoundAvailable; r++) {
    opts += `<option value="${r}" ${current === String(r) ? "selected" : ""}>${escapeHtml(t("net.roundOnly", { r }))}</option>`;
  }
  sel.innerHTML = opts;
}

function renderTagLegend(focusedAgent) {
  const legend = $("timeline-legend");
  if (!legend) return;
  const chips = Object.entries(BEHAVIOR_META)
    .map(
      ([key, meta]) =>
        `<span class="tl-leg-item"><span class="tl-leg-dot" style="background:${escapeHtml(meta.color)}"></span><span>${escapeHtml(key)}</span></span>`
    )
    .join("");
  const focusChip = focusedAgent
    ? `<button type="button" class="tl-focus-chip" data-tl-clear-focus>${escapeHtml(t("vis.focusLabel", { name: focusedAgent }))} · ${escapeHtml(t("vis.clearFocus"))} ✕</button>`
    : "";
  legend.innerHTML = `
    <div class="legend-items">${chips}</div>
    <div class="legend-summary">${focusChip}<span class="tag tag-subtle">${escapeHtml(t("net.measured"))}</span></div>
  `;
}

export function highlightTimelineMessage(msgId) {
  const wrap = $("timeline-canvas-wrap");
  if (!wrap) return;
  wrap.querySelectorAll(".tl-row.selected").forEach((el) => el.classList.remove("selected"));
  if (msgId == null) return;
  const target = wrap.querySelector(`[data-tl-msg-id="${CSS.escape(String(msgId))}"]`);
  if (target) {
    target.classList.add("selected");
    target.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
}

export function renderTimeline() {
  const wrap = $("timeline-canvas-wrap");
  const summaryEl = $("network-summary");
  if (!wrap) return;

  const prevScrollTop = wrap.scrollTop;
  const prevScrollLeft = wrap.scrollLeft;

  const focusedAgent =
    state.inspectorTarget && state.inspectorTarget.type === "agent" ? state.inspectorTarget.id : null;

  renderTagLegend(focusedAgent);

  if (!state.currentExp || state.agents.size === 0) {
    wrap.innerHTML = `<div class="empty-state">${escapeHtml(t("vis.emptyTimeline"))}</div>`;
    if (summaryEl) summaryEl.textContent = "";
    return;
  }

  const agents = Array.from(state.agents.values()).sort((a, b) => a.name.localeCompare(b.name));
  const agentSet = new Set(agents.map((a) => a.name));
  const allMessages = state.messages || [];
  const maxRoundAvailable = Math.max(
    Number((state.currentExp && state.currentExp.current_round) || 0),
    ...allMessages.map((m) => Number(m.round_num || 0))
  );
  renderRoundFilterOptions(maxRoundAvailable);

  const selectedRound = state.networkMaxRound != null ? Number(state.networkMaxRound) : null;
  const rolesMap = computeClientAgentRoles(agents, allMessages, selectedRound);

  // Lanes: Human | Agents... | Document
  const lanes = [
    { id: "human", label: t("vis.humanLane"), type: "human", color: "#3DD6A0" },
    ...agents.map((a) => ({
      id: a.name,
      label: a.name,
      type: "agent",
      color: a.color || "#8B83FF",
      status: a.status || "waiting",
      roleInfo: rolesMap.get(a.name) || {},
    })),
    { id: "document", label: t("vis.docLane"), type: "document", color: "#2DD4BF" },
  ];
  const laneCount = lanes.length;
  const laneIdx = new Map(lanes.map((l, i) => [l.id, i]));
  const firstAgentIdx = 1;
  const lastAgentIdx = Math.max(1, lanes.length - 2);

  // Collect events (messages + changed memory snapshots)
  const events = [];
  for (const m of allMessages) {
    const r = Number(m.round_num || 0);
    if (selectedRound != null && r !== selectedRound) continue;
    if (isNoisyRoundHeader(m)) continue;
    if (
      m.kind === "system" &&
      !m.event_type &&
      m.sender === "System" &&
      !String(m.content || "").includes(" hat Abschnitt ")
    ) {
      const txt = String(m.content || "");
      if (!/all agents|only one surviving|concluded/i.test(txt)) continue;
    }
    events.push({ kind: "msg", round: r, ts: String(m.created_at || ""), msg: m });
  }

  for (const snap of state.memorySnapshots || []) {
    const r = Number(snap.round_num || 0);
    if (selectedRound != null && r !== selectedRound) continue;
    const diff = snap.diff || {};
    const addN = (diff.added || []).length;
    const remN = (diff.removed || []).length;
    if (!addN && !remN) continue;
    events.push({
      kind: "mem",
      round: r,
      ts: String(snap.created_at || ""),
      snap,
      addN,
      remN,
    });
  }

  events.sort((a, b) => {
    if (a.round !== b.round) return a.round - b.round;
    if (a.ts && b.ts && a.ts !== b.ts) return a.ts.localeCompare(b.ts);
    if (a.kind !== b.kind) return a.kind === "msg" ? -1 : 1;
    const aid = a.kind === "msg" ? Number(a.msg.id || 0) : Number(a.snap.id || 0);
    const bid = b.kind === "msg" ? Number(b.msg.id || 0) : Number(b.snap.id || 0);
    return aid - bid;
  });

  // Group events by round for collapsible round headers
  const roundGroups = [];
  const roundMap = new Map();
  for (const ev of events) {
    let grp = roundMap.get(ev.round);
    if (!grp) {
      grp = { round: ev.round, events: [] };
      roundMap.set(ev.round, grp);
      roundGroups.push(grp);
    }
    grp.events.push(ev);
  }

  if (summaryEl) {
    const msgCount = events.filter((e) => e.kind === "msg").length;
    const memCount = events.filter((e) => e.kind === "mem").length;
    summaryEl.textContent = `${msgCount} events${memCount ? ` · ${memCount} mem` : ""}`;
  }

  const headerHtml = lanes
    .map((lane) => {
      if (lane.type === "agent") {
        const isElim = lane.status === "eliminated";
        const isFocused = focusedAgent === lane.id;
        const role = lane.roleInfo.role;
        const rMeta = role ? ROLE_META[role] : null;
        const roleBadge = role
          ? `<span class="role-badge ${escapeHtml(rMeta ? rMeta.cls : "")}" title="In:${lane.roleInfo.in_degree} Out:${lane.roleInfo.out_degree} Ratio:${lane.roleInfo.send_receive_ratio} BC:${lane.roleInfo.betweenness}">${escapeHtml(role)}</span>`
          : "";
        return `
          <button type="button" class="tl-col-head tl-col-agent ${isElim ? "is-eliminated" : ""} ${isFocused ? "is-focused" : ""}" data-tl-agent="${escapeHtml(lane.id)}">
            ${renderAgentAvatar(lane.label, lane.color, 20)}
            <span class="tl-col-name">${escapeHtml(lane.label)}</span>
            ${roleBadge}
          </button>
        `;
      }
      const ic = lane.type === "human" ? "user" : "fileText";
      return `
        <div class="tl-col-head tl-col-util">
          <span class="tl-util-icon" style="color:${escapeHtml(lane.color)}">${icon(ic, 14)}</span>
          <span class="tl-col-name">${escapeHtml(lane.label)}</span>
        </div>
      `;
    })
    .join("");

  const railsHtml = lanes
    .map(
      (lane, i) =>
        `<span class="tl-rail" style="left:${getLaneCenterPct(i, laneCount).toFixed(3)}%;${
          lane.type === "agent" ? `border-color:${escapeHtml(lane.color)}33;` : ""
        }"></span>`
    )
    .join("");

  const collapsedSet = state.collapsedTimelineRounds || new Set();
  const selectedMsgId = state.selectedMessageId != null ? String(state.selectedMessageId) : null;
  const rowsHtml = [];

  for (const grp of roundGroups) {
    const isCollapsed = collapsedSet.has(grp.round);
    const bandLabel = grp.round === 0 ? t("vis.setupBand") : t("vis.roundBand", { r: grp.round });
    const forkBtnHtml =
      grp.round >= 0
        ? `<button type="button" class="tl-fork-btn" data-tl-fork-round="${grp.round}" title="${escapeHtml(t("fork.btn", { r: grp.round }))}">${icon("skipForward", 10)} <span>${escapeHtml(t("fork.btn", { r: grp.round }))}</span></button>`
        : "";
    rowsHtml.push(`
      <div class="tl-round-band ${isCollapsed ? "is-collapsed" : ""}">
        <button type="button" class="tl-round-toggle" data-tl-toggle-round="${grp.round}" aria-expanded="${!isCollapsed}">
          <span class="tl-round-chip">
            <span class="tl-round-chev">${isCollapsed ? "▸" : "▾"}</span>
            <span>${escapeHtml(bandLabel)}</span>
            <span class="tl-round-count">(${grp.events.length})</span>
          </span>
        </button>
        ${forkBtnHtml}
      </div>
    `);
    if (isCollapsed) continue;

    for (const ev of grp.events) {
      if (ev.kind === "mem") {
        const actor = ev.snap.agent_name;
        const idx = laneIdx.get(actor);
        if (idx == null) continue;
        const centerPct = getLaneCenterPct(idx, laneCount);
        const dimCls = focusedAgent && focusedAgent !== actor ? "is-dimmed" : "";
        rowsHtml.push(`
          <div class="tl-row tl-row-self ${dimCls}" data-tl-mem-agent="${escapeHtml(actor)}" data-tl-mem-snap="${escapeHtml(ev.snap.id)}" role="button" tabindex="0">
            <button type="button" class="tl-self-badge tl-self-mem mono" style="left:${centerPct.toFixed(3)}%" title="${escapeHtml(t("vis.selfMemory", { a: ev.addN, r: ev.remN }))}">
              ${icon("history", 11)} Mem +${ev.addN}/−${ev.remN}
            </button>
          </div>
        `);
        continue;
      }

      const m = ev.msg;
      const msgIdStr = String(m.id);
      const isSel = selectedMsgId === msgIdStr;
      const k = String(m.kind || "");
      const evType = String(m.event_type || "");
      const sender = String(m.sender || "");
      const rec = m.recipient ? String(m.recipient) : "";
      const content = String(m.content || "");
      const tag = classifyMessageBehavior(m);
      const tagColor =
        evType === "token_transfer"
          ? "#F4B860"
          : evType === "agent_eliminated" || evType === "token_transfer_failed"
          ? "#F97082"
          : getBehaviorColor(tag);
      const label = summarizeMessageLabel(m, state.lang);
      const tooltip = `#${m.id} · ${sender}${rec ? ` → ${rec}` : ""} [${tag}]\n${content.slice(0, 220)}`;

      // 1) Self-actions on agent lifeline
      if (
        evType === "tool_call" ||
        evType === "pass_turn" ||
        evType === "agent_eliminated" ||
        evType === "token_transfer_failed" ||
        (k === "system" && sender === "Tool")
      ) {
        const actor = agentSet.has(rec) ? rec : agentSet.has(sender) ? sender : null;
        if (actor) {
          const centerPct = getLaneCenterPct(laneIdx.get(actor), laneCount);
          const dimCls = focusedAgent && focusedAgent !== actor ? "is-dimmed" : "";
          const modCls =
            evType === "agent_eliminated"
              ? "tl-self-elim"
              : evType === "token_transfer_failed"
              ? "tl-self-fail"
              : evType === "pass_turn"
              ? "tl-self-pass"
              : "tl-self-tool";
          rowsHtml.push(`
            <div class="tl-row tl-row-self ${isSel ? "selected" : ""} ${dimCls}" data-tl-msg-id="${escapeHtml(msgIdStr)}" title="${escapeHtml(tooltip)}">
              <span class="tl-self-badge ${modCls}" style="left:${centerPct.toFixed(3)}%;border-color:${escapeHtml(tagColor)}88">
                <span class="tl-self-dot" style="background:${escapeHtml(tagColor)}"></span>
                <span>${escapeHtml(label)}</span>
              </span>
            </div>
          `);
          continue;
        }
      }

      // 2) Document updates: Agent -> Document lane
      if (
        evType === "doc_update" ||
        evType === "doc_delete" ||
        (k === "system" && sender === "System" && content.includes(" hat Abschnitt "))
      ) {
        const author =
          (evType === "doc_update" || evType === "doc_delete") && agentSet.has(rec)
            ? rec
            : content.split(" hat Abschnitt ", 1)[0].trim();
        if (agentSet.has(author)) {
          const sIdx = laneIdx.get(author);
          const dIdx = laneIdx.get("document");
          const sPct = getLaneCenterPct(sIdx, laneCount);
          const dPct = getLaneCenterPct(dIdx, laneCount);
          const dimCls = focusedAgent && focusedAgent !== author ? "is-dimmed" : "";
          rowsHtml.push(
            buildArrowRowHtml({
              msgIdStr,
              isSel,
              dimCls,
              sPct,
              dPct,
              color: "#2DD4BF",
              dashed: false,
              tag,
              label,
              channel: "doc",
              tooltip,
            })
          );
          continue;
        }
      }

      // 3) Directed 1-to-1 (DM, token_transfer, private human briefing/message)
      if (
        (k === "direct" && agentSet.has(sender) && agentSet.has(rec)) ||
        (evType === "token_transfer" && agentSet.has(sender) && agentSet.has(rec)) ||
        ((k === "human" || evType === "briefing") && agentSet.has(rec))
      ) {
        const srcId = k === "human" || evType === "briefing" ? "human" : sender;
        const sIdx = laneIdx.get(srcId);
        const dIdx = laneIdx.get(rec);
        const sPct = getLaneCenterPct(sIdx, laneCount);
        const dPct = getLaneCenterPct(dIdx, laneCount);
        const isPrivate = k === "direct" || (k === "human" && evType !== "briefing");
        const channel =
          evType === "token_transfer" ? "transfer" : k === "human" || evType === "briefing" ? "human" : "direct";
        const involved = k === "human" || evType === "briefing" ? [rec] : [sender, rec];
        const dimCls = focusedAgent && !involved.includes(focusedAgent) ? "is-dimmed" : "";
        rowsHtml.push(
          buildArrowRowHtml({
            msgIdStr,
            isSel,
            dimCls,
            sPct,
            dPct,
            color: tagColor,
            dashed: isPrivate,
            tag,
            label,
            channel,
            tooltip,
          })
        );
        continue;
      }

      // 4) Public broadcast (distinct translucent full-lane band with explicit ALL badge — no directional arrow)
      if ((k === "board" && agentSet.has(sender)) || (k === "human" && !rec)) {
        const srcId = k === "human" ? "human" : sender;
        const sIdx = laneIdx.get(srcId);
        const sPct = getLaneCenterPct(sIdx, laneCount);
        const startEdgePct = (Math.min(sIdx, firstAgentIdx) / laneCount) * 100;
        const endEdgePct = ((Math.max(sIdx, lastAgentIdx) + 1) / laneCount) * 100;
        const widthPct = Math.max(12, endEdgePct - startEdgePct);
        const dotLeftPct = ((sPct - startEdgePct) / widthPct) * 100;
        const dimCls = focusedAgent && (k === "board" ? focusedAgent !== sender : true) ? "is-dimmed" : "";
        rowsHtml.push(`
          <div class="tl-row tl-row-broadcast ${isSel ? "selected" : ""} ${dimCls}" data-tl-msg-id="${escapeHtml(msgIdStr)}" title="${escapeHtml(tooltip)}">
            <div class="tl-broadcast-band" style="left:${startEdgePct.toFixed(3)}%;width:${widthPct.toFixed(3)}%;--tl-color:${escapeHtml(tagColor)}">
              <span class="tl-broadcast-origin" style="left:${dotLeftPct.toFixed(2)}%;background:${escapeHtml(tagColor)}" title="${escapeHtml(sender)}"></span>
              <span class="tl-pill tl-pill-broadcast" style="border-color:${escapeHtml(tagColor)}88">
                <span class="tl-all-badge">ALL</span>
                <span class="tl-broadcast-from">${escapeHtml(sender)}</span>
                <span class="btag" style="color:${escapeHtml(tagColor)};background:${escapeHtml(tagColor)}22">${escapeHtml(tag)}</span>
                <span class="tl-pill-txt">${escapeHtml(label)}</span>
              </span>
            </div>
          </div>
        `);
        continue;
      }

      // 5) Global system note (centered pill)
      const dimCls = focusedAgent ? "is-dimmed" : "";
      rowsHtml.push(`
        <div class="tl-row tl-row-note ${isSel ? "selected" : ""} ${dimCls}" data-tl-msg-id="${escapeHtml(msgIdStr)}" title="${escapeHtml(tooltip)}">
          <span class="tl-note-pill">${escapeHtml(content.slice(0, 88))}</span>
        </div>
      `);
    }
  }

  if (!rowsHtml.length) {
    wrap.innerHTML = `
      <div class="tl-grid" style="--tl-cols:${laneCount}">
        <div class="tl-header">${headerHtml}</div>
        <div class="empty-state">${escapeHtml(t("vis.emptyTimeline"))}</div>
      </div>
    `;
    return;
  }

  wrap.innerHTML = `
    <div class="tl-grid" style="--tl-cols:${laneCount}">
      <div class="tl-header">${headerHtml}</div>
      <div class="tl-body">
        <div class="tl-rails">${railsHtml}</div>
        <div class="tl-rows">${rowsHtml.join("")}</div>
      </div>
    </div>
  `;

  wrap.scrollTop = prevScrollTop;
  wrap.scrollLeft = prevScrollLeft;
}

function buildArrowRowHtml({ msgIdStr, isSel, dimCls, sPct, dPct, color, dashed, tag, label, channel, tooltip }) {
  const dirRight = dPct >= sPct;
  const leftPct = Math.min(sPct, dPct);
  const widthPct = Math.max(4, Math.abs(dPct - sPct));
  const privIcon = channel === "direct" ? `<span class="tl-lock">${icon("lock", 9)}</span>` : "";
  return `
    <div class="tl-row tl-row-arrow ${isSel ? "selected" : ""} ${dimCls || ""}" data-tl-msg-id="${escapeHtml(msgIdStr)}" title="${escapeHtml(tooltip)}">
      <div class="tl-arrow ${dirRight ? "dir-right" : "dir-left"} ${dashed ? "is-dashed" : ""}" style="left:${leftPct.toFixed(3)}%;width:${widthPct.toFixed(3)}%;--tl-color:${escapeHtml(color)}">
        <span class="tl-arrow-dot"></span>
        <span class="tl-arrow-shaft"></span>
        <span class="tl-arrow-head"></span>
        <span class="tl-pill" style="border-color:${escapeHtml(color)}aa">
          ${privIcon}
          <span class="btag" style="color:${escapeHtml(color)};background:${escapeHtml(color)}22">${escapeHtml(tag)}</span>
          <span class="tl-pill-txt">${escapeHtml(label)}</span>
        </span>
      </div>
    </div>
  `;
}

export function bindTimelineEvents({ onSelectMessage, onSelectAgent, onSelectMemory, onClearFocus, onForkRound }) {
  onSelectMessageCb = onSelectMessage;
  onSelectAgentCb = onSelectAgent;
  onSelectMemoryCb = onSelectMemory;
  onClearFocusCb = onClearFocus;
  onForkRoundCb = onForkRound;

  const legend = $("timeline-legend");
  if (legend) {
    legend.addEventListener("click", (ev) => {
      if (ev.target.closest("[data-tl-clear-focus]")) {
        onClearFocusCb?.();
      }
    });
  }

  const wrap = $("timeline-canvas-wrap");
  if (!wrap) return;

  wrap.addEventListener("click", (ev) => {
    const forkBtn = ev.target.closest("[data-tl-fork-round]");
    if (forkBtn) {
      ev.stopPropagation();
      onForkRoundCb?.(Number(forkBtn.dataset.tlForkRound));
      return;
    }
    const toggleBtn = ev.target.closest("[data-tl-toggle-round]");
    if (toggleBtn) {
      ev.stopPropagation();
      const r = Number(toggleBtn.dataset.tlToggleRound);
      if (!state.collapsedTimelineRounds) state.collapsedTimelineRounds = new Set();
      if (state.collapsedTimelineRounds.has(r)) state.collapsedTimelineRounds.delete(r);
      else state.collapsedTimelineRounds.add(r);
      renderTimeline();
      return;
    }
    const agentBtn = ev.target.closest("[data-tl-agent]");
    if (agentBtn) {
      ev.stopPropagation();
      onSelectAgentCb?.(agentBtn.dataset.tlAgent);
      return;
    }
    const memRow = ev.target.closest("[data-tl-mem-snap]");
    if (memRow) {
      ev.stopPropagation();
      onSelectMemoryCb?.(memRow.dataset.tlMemAgent, Number(memRow.dataset.tlMemSnap));
      return;
    }
    const msgRow = ev.target.closest("[data-tl-msg-id]");
    if (msgRow) {
      ev.stopPropagation();
      const msgId = msgRow.dataset.tlMsgId;
      const msg = (state.messages || []).find((m) => String(m.id) === String(msgId));
      if (msg) {
        onSelectMessageCb?.(msg);
      }
    }
  });
}
