import { t } from "../i18n.js";
import { escapeHtml } from "../markdown.js";
import { $, getAgentColor, state } from "../state.js";

const SVG_W = 760;
const SVG_H = 520;
const CENTER = { x: 380, y: 250 };
const RX = 225;
const RY = 165;

const activePulseFrames = new Set();
let replayTimers = [];
let hoveredNodeId = null;
let lastGraph = { nodes: new Map(), edges: [] };
let lastPulseLayer = null;
let onSelectNodeCb = null;
let onSelectEdgeCb = null;

function stopAllAnimations() {
  for (const id of activePulseFrames) {
    window.cancelAnimationFrame(id);
  }
  activePulseFrames.clear();
  for (const t of replayTimers) {
    window.clearTimeout(t);
  }
  replayTimers = [];
}

function getAgentPosition(index, total) {
  const count = Math.max(1, total);
  const angle = -Math.PI / 2 + (index * 2 * Math.PI) / count;
  return {
    x: Math.round(CENTER.x + RX * Math.cos(angle)),
    y: Math.round(CENTER.y + RY * Math.sin(angle)),
  };
}

function computeLocalNetworkData() {
  const exp = state.currentExp;
  const agents = Array.from(state.agents.values()).sort((a, b) => a.name.localeCompare(b.name));
  const allMessages = state.messages || [];
  const docSections = state.documentSections || [];
  const maxRoundAvailable = Math.max(
    Number((exp && exp.current_round) || 0),
    ...allMessages.map((m) => Number(m.round_num || 0))
  );
  const maxRound = state.networkMaxRound;
  const messages =
    maxRound != null ? allMessages.filter((m) => Number(m.round_num || 0) <= Number(maxRound)) : allMessages;

  const agentSet = new Set(agents.map((a) => a.name));
  const counts = new Map();
  for (const a of agents) {
    counts.set(a.name, { sent: 0, dmSent: 0, dmRecv: 0, doc: 0, tool: 0 });
  }
  const edgeMap = new Map();

  const addEdge = (source, target, kind, msgId, roundNum) => {
    const key = `${source}|${target}|${kind}`;
    let e = edgeMap.get(key);
    if (!e) {
      e = { key, source, target, kind, count: 0, lastRound: 0, messageIds: [] };
      edgeMap.set(key, e);
    }
    e.count += 1;
    e.lastRound = Math.max(e.lastRound, Number(roundNum || 0));
    e.messageIds.push(msgId);
  };

  let boardCount = 0;
  let dmCount = 0;
  let docCount = 0;
  let toolCount = 0;
  let humanCount = 0;
  let transferCount = 0;

  for (const m of messages) {
    const r = Number(m.round_num || 0);
    const s = String(m.sender || "");
    const rec = m.recipient;
    const k = String(m.kind || "");
    const content = String(m.content || "");

    if (m.event_type === "token_transfer" && agentSet.has(s) && rec && agentSet.has(rec)) {
      transferCount += 1;
      addEdge(s, rec, "transfer", m.id, r);
    } else if (k === "board" && agentSet.has(s)) {
      boardCount += 1;
      counts.get(s).sent += 1;
      addEdge(s, "board", "board", m.id, r);
    } else if (k === "direct" && agentSet.has(s) && rec && agentSet.has(rec)) {
      dmCount += 1;
      counts.get(s).sent += 1;
      counts.get(s).dmSent += 1;
      counts.get(rec).dmRecv += 1;
      addEdge(s, rec, "direct", m.id, r);
    } else if (k === "human") {
      humanCount += 1;
      if (rec && agentSet.has(rec)) {
        addEdge("human", rec, "human", m.id, r);
      } else {
        addEdge("human", "board", "human", m.id, r);
      }
    } else if (k === "system" && s === "Tool") {
      toolCount += 1;
      if (rec && agentSet.has(rec)) {
        counts.get(rec).tool += 1;
        addEdge(rec, "tools", "tool", m.id, r);
      }
    } else if (
      m.event_type === "doc_update" ||
      m.event_type === "doc_delete" ||
      (k === "system" && s === "System" && content.includes(" hat Abschnitt "))
    ) {
      const author =
        (m.event_type === "doc_update" || m.event_type === "doc_delete") && rec && agentSet.has(rec)
          ? rec
          : content.split(" hat Abschnitt ", 1)[0].trim();
      if (agentSet.has(author)) {
        docCount += 1;
        counts.get(author).doc += 1;
        addEdge(author, "document", "document", m.id, r);
      }
    }
  }

  const nodePositions = new Map();
  agents.forEach((a, idx) => {
    const pos = getAgentPosition(idx, agents.length);
    nodePositions.set(a.name, {
      id: a.name,
      label: a.name,
      type: "agent",
      x: pos.x,
      y: pos.y,
      color: a.color || "#8B83FF",
      status: a.status || "waiting",
      isNext: Boolean(exp && exp.status === "running" && exp.next_agent === a.name && a.status !== "thinking"),
      stats: counts.get(a.name),
    });
  });

  nodePositions.set("board", {
    id: "board",
    label: t("net.boardNode"),
    type: "board",
    x: CENTER.x,
    y: CENTER.y,
    color: "#8B83FF",
    count: boardCount + humanCount,
  });
  nodePositions.set("document", {
    id: "document",
    label: t("net.docNode"),
    type: "document",
    x: 682,
    y: 446,
    color: "#3DD6A0",
    count: docSections.length,
    updates: docCount,
  });
  nodePositions.set("human", {
    id: "human",
    label: t("net.humanNode"),
    type: "human",
    x: 78,
    y: 446,
    color: "#3DD6A0",
    count: humanCount,
  });
  const showTools = Boolean((exp && exp.sandbox_env && exp.sandbox_env !== "none") || toolCount > 0);
  if (showTools) {
    nodePositions.set("tools", {
      id: "tools",
      label: "Tools",
      type: "tools",
      x: 682,
      y: 74,
      color: "#5CC8FF",
      count: toolCount,
    });
  }

  return {
    nodes: nodePositions,
    edges: Array.from(edgeMap.values()),
    summary: { boardCount, dmCount, docCount, toolCount, humanCount, transferCount, maxRoundAvailable },
  };
}

function edgeMatchesLens(edge, lens) {
  if (lens === "direct") return edge.kind === "direct" || edge.kind === "human" || edge.kind === "transfer";
  if (lens === "work") return edge.kind === "document" || edge.kind === "tool" || edge.kind === "board";
  return true;
}

function edgeGeometry(src, dst, kind) {
  if (kind === "direct" || kind === "transfer" || (kind === "human" && dst.type === "agent")) {
    const dx = dst.x - src.x;
    const dy = dst.y - src.y;
    const dist = Math.hypot(dx, dy) || 1;
    const nx = -dy / dist;
    const ny = dx / dist;
    const curve = Math.min(58, Math.max(24, dist * 0.16));
    const cx = (src.x + dst.x) / 2 + nx * curve;
    const cy = (src.y + dst.y) / 2 + ny * curve;
    const midX = 0.25 * src.x + 0.5 * cx + 0.25 * dst.x;
    const midY = 0.25 * src.y + 0.5 * cy + 0.25 * dst.y;
    return {
      isQuad: true,
      d: `M ${src.x} ${src.y} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${dst.x} ${dst.y}`,
      p0: src,
      p1: { x: cx, y: cy },
      p2: dst,
      mid: { x: midX, y: midY },
    };
  }
  return {
    isQuad: false,
    d: `M ${src.x} ${src.y} L ${dst.x} ${dst.y}`,
    p0: src,
    p2: dst,
    mid: { x: (src.x + dst.x) / 2, y: (src.y + dst.y) / 2 },
  };
}

function edgePointAt(geom, t) {
  if (geom.isQuad) {
    const mt = 1 - t;
    return {
      x: mt * mt * geom.p0.x + 2 * mt * t * geom.p1.x + t * t * geom.p2.x,
      y: mt * mt * geom.p0.y + 2 * mt * t * geom.p1.y + t * t * geom.p2.y,
    };
  }
  return {
    x: geom.p0.x + (geom.p2.x - geom.p0.x) * t,
    y: geom.p0.y + (geom.p2.y - geom.p0.y) * t,
  };
}

function renderRoundFilterOptions(maxRoundAvailable) {
  const sel = $("network-round-filter");
  if (!sel) return;
  const current = state.networkMaxRound != null ? String(state.networkMaxRound) : "";
  let opts = `<option value="">${escapeHtml(t("net.allRounds"))}</option>`;
  for (let r = 1; r <= maxRoundAvailable; r++) {
    opts += `<option value="${r}" ${current === String(r) ? "selected" : ""}>${escapeHtml(t("net.upToRound", { r }))}</option>`;
  }
  sel.innerHTML = opts;
}

function applyHoverHighlight(svg, nodeId) {
  hoveredNodeId = nodeId;
  const edgeEls = svg.querySelectorAll("[data-edge-key]");
  const nodeEls = svg.querySelectorAll("[data-node-id]");
  if (!nodeId) {
    edgeEls.forEach((el) => el.classList.remove("dimmed", "highlighted"));
    nodeEls.forEach((el) => el.classList.remove("dimmed"));
    return;
  }
  const connected = new Set([nodeId]);
  edgeEls.forEach((el) => {
    const src = el.dataset.src;
    const dst = el.dataset.dst;
    if (src === nodeId || dst === nodeId) {
      el.classList.add("highlighted");
      el.classList.remove("dimmed");
      connected.add(src);
      connected.add(dst);
    } else {
      el.classList.add("dimmed");
      el.classList.remove("highlighted");
    }
  });
  nodeEls.forEach((el) => {
    el.classList.toggle("dimmed", !connected.has(el.dataset.nodeId));
  });
}

export function renderNetwork() {
  const wrap = $("network-canvas-wrap");
  const summaryEl = $("network-summary");
  if (!wrap) return;

  if (!state.currentExp || state.agents.size === 0) {
    stopAllAnimations();
    wrap.innerHTML = `<div class="empty-state">${escapeHtml(t("net.empty"))}</div>`;
    if (summaryEl) summaryEl.textContent = "";
    lastGraph = { nodes: new Map(), edges: [] };
    lastPulseLayer = null;
    return;
  }

  const graph = computeLocalNetworkData();
  lastGraph = graph;
  renderRoundFilterOptions(graph.summary.maxRoundAvailable);

  const visibleEdges = graph.edges.filter((e) => edgeMatchesLens(e, state.networkLens));
  const selectedEdgeKey =
    state.inspectorTarget && state.inspectorTarget.type === "edge" ? state.inspectorTarget.id : null;
  const selectedAgentId =
    state.inspectorTarget && state.inspectorTarget.type === "agent" ? state.inspectorTarget.id : null;

  const edgesSvg = visibleEdges
    .map((e) => {
      const src = graph.nodes.get(e.source);
      const dst = graph.nodes.get(e.target);
      if (!src || !dst) return "";
      const geom = edgeGeometry(src, dst, e.kind);
      const strokeWidth = Math.min(6.5, 1.4 + Math.sqrt(e.count) * 1.15);
      const isSelected = selectedEdgeKey === e.key;
      const strokeColor =
        e.kind === "transfer"
          ? "#F4B860"
          : e.kind === "direct"
          ? src.color || "#8B83FF"
          : e.kind === "document"
          ? "#3DD6A0"
          : e.kind === "human"
          ? "#3DD6A0"
          : e.kind === "tool"
          ? "#5CC8FF"
          : "var(--border)";
      const dash =
        e.kind === "transfer"
          ? "stroke-dasharray='7 3'"
          : e.kind === "direct"
          ? "stroke-dasharray='6 5'"
          : e.kind === "tool"
          ? "stroke-dasharray='2 5'"
          : e.kind === "document"
          ? "stroke-dasharray='4 3'"
          : "";
      const titleText = `${e.source} → ${e.target} (${e.count}×)`;
      return `
        <g class="net-edge ${isSelected ? "selected" : ""} net-edge-${e.kind}" data-edge-key="${escapeHtml(e.key)}" data-src="${escapeHtml(e.source)}" data-dst="${escapeHtml(e.target)}">
          <title>${escapeHtml(titleText)}</title>
          <path class="net-edge-hit" d="${geom.d}" fill="none" stroke="transparent" stroke-width="16"/>
          <path class="net-edge-line" d="${geom.d}" fill="none" stroke="${escapeHtml(strokeColor)}" stroke-width="${strokeWidth.toFixed(2)}" ${dash}/>
          ${e.count > 0 && (e.kind === "direct" || e.kind === "transfer" || isSelected || e.kind === "document" || e.kind === "tool")
            ? `<g class="net-edge-pill" transform="translate(${geom.mid.x.toFixed(1)}, ${geom.mid.y.toFixed(1)})">
                 <rect x="-11" y="-9" width="22" height="18" rx="9" fill="var(--surface-elevated)" stroke="${escapeHtml(strokeColor)}" stroke-width="1"/>
                 <text text-anchor="middle" dominant-baseline="central" class="net-count-txt">${e.count}</text>
               </g>`
            : ""}
        </g>
      `;
    })
    .join("");

  const nodesSvg = Array.from(graph.nodes.values())
    .map((n) => {
      if (n.type === "agent") {
        const isThinking = n.status === "thinking";
        const isEliminated = n.status === "eliminated";
        const isSelected = selectedAgentId === n.id;
        const totalOut = n.stats ? n.stats.sent + n.stats.doc + n.stats.tool : 0;
        const labelShort = n.label;
        return `
          <g class="net-node net-node-agent ${isThinking ? "is-thinking" : ""} ${isEliminated ? "is-eliminated" : ""} ${isSelected ? "selected" : ""}" data-node-id="${escapeHtml(n.id)}" transform="translate(${n.x}, ${n.y})">
            ${isThinking ? `<circle r="34" fill="${escapeHtml(n.color)}" opacity="0.22" class="net-pulse-halo"/>` : ""}
            ${n.isNext ? `<circle r="30" fill="none" stroke="${escapeHtml(n.color)}" stroke-width="1.5" stroke-dasharray="4 4" opacity="0.8"/>` : ""}
            <circle r="24" fill="var(--surface)" stroke="${escapeHtml(n.color)}" stroke-width="${isSelected ? 3.2 : 2.2}" ${isEliminated ? `stroke-dasharray="4 3"` : ""}/>
            <circle r="10" fill="${escapeHtml(n.color)}" opacity="0.85"/>
            <text y="40" text-anchor="middle" class="net-label">${escapeHtml(labelShort)}</text>
            <g transform="translate(18, -18)">
              <circle r="9.5" fill="var(--surface-elevated)" stroke="var(--border)" stroke-width="1"/>
              <text text-anchor="middle" dominant-baseline="central" class="net-badge-txt">${totalOut}</text>
            </g>
          </g>
        `;
      }
      if (n.type === "board") {
        return `
          <g class="net-node net-node-hub" data-node-id="board" transform="translate(${n.x}, ${n.y})">
            <polygon points="0,-28 28,0 0,28 -28,0" fill="var(--surface-elevated)" stroke="var(--accent)" stroke-width="1.8"/>
            <text y="1" text-anchor="middle" dominant-baseline="central" class="net-hub-count">${n.count}</text>
            <text y="44" text-anchor="middle" class="net-label-muted">${escapeHtml(t("net.boardNode"))}</text>
          </g>
        `;
      }
      const dimmed = n.count === 0 && (n.updates || 0) === 0;
      return `
        <g class="net-node net-node-util ${dimmed ? "is-idle" : ""}" data-node-id="${escapeHtml(n.id)}" transform="translate(${n.x}, ${n.y})">
          <rect x="-24" y="-19" width="48" height="38" rx="10" fill="var(--surface)" stroke="${escapeHtml(n.color)}" stroke-width="1.5"/>
          <text text-anchor="middle" dominant-baseline="central" class="net-hub-count">${n.type === "document" ? `${n.count}§` : n.count}</text>
          <text y="33" text-anchor="middle" class="net-label-muted">${escapeHtml(n.label)}</text>
        </g>
      `;
    })
    .join("");

  wrap.innerHTML = `
    <svg id="network-svg" class="network-svg" viewBox="0 0 ${SVG_W} ${SVG_H}" role="img" aria-label="Kommunikationsnetzwerk">
      <defs>
        <filter id="pulseGlow" x="-60%" y="-60%" width="220%" height="220%">
          <feGaussianBlur stdDeviation="3.2" result="blur"/>
          <feMerge>
            <feMergeNode in="blur"/>
            <feMergeNode in="SourceGraphic"/>
          </feMerge>
        </filter>
      </defs>
      <g class="net-edges-layer">${edgesSvg}</g>
      <g class="net-pulses-layer"></g>
      <g class="net-nodes-layer">${nodesSvg}</g>
    </svg>
  `;

  const svg = wrap.querySelector("#network-svg");
  lastPulseLayer = svg.querySelector(".net-pulses-layer");

  if (summaryEl) {
    const s = graph.summary;
    summaryEl.textContent = t("net.summary", { b: s.boardCount, d: s.dmCount, doc: s.docCount }) + (s.toolCount ? ` · ${s.toolCount} Tools` : "");
  }

  svg.querySelectorAll("[data-node-id]").forEach((nodeEl) => {
    const id = nodeEl.dataset.nodeId;
    nodeEl.addEventListener("mouseenter", () => applyHoverHighlight(svg, id));
    nodeEl.addEventListener("mouseleave", () => applyHoverHighlight(svg, null));
    nodeEl.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const info = graph.nodes.get(id);
      if (info && info.type === "agent" && onSelectNodeCb) {
        onSelectNodeCb(id);
      }
    });
  });

  svg.querySelectorAll("[data-edge-key]").forEach((edgeEl) => {
    edgeEl.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const edge = graph.edges.find((item) => item.key === edgeEl.dataset.edgeKey);
      if (edge && onSelectEdgeCb) {
        onSelectEdgeCb(edge);
      }
    });
  });

  if (hoveredNodeId) {
    applyHoverHighlight(svg, hoveredNodeId);
  }
}

export function animateMessagePulse(msg) {
  if (!lastPulseLayer || !msg) return;
  if (state.liveSubView === "feed") return;

  const s = String(msg.sender || "");
  const rec = msg.recipient;
  const k = String(msg.kind || "");
  const content = String(msg.content || "");
  let srcId = null;
  let dstId = null;
  let pulseKind = k;

  if (msg.event_type === "token_transfer") {
    srcId = s;
    dstId = rec;
    pulseKind = "transfer";
  } else if (k === "board") {
    srcId = s;
    dstId = "board";
  } else if (k === "direct") {
    srcId = s;
    dstId = rec;
  } else if (k === "human") {
    srcId = "human";
    dstId = rec && lastGraph.nodes.has(rec) ? rec : "board";
  } else if (k === "system" && s === "Tool") {
    srcId = rec;
    dstId = "tools";
    pulseKind = "tool";
  } else if (
    msg.event_type === "doc_update" ||
    msg.event_type === "doc_delete" ||
    (k === "system" && s === "System" && content.includes(" hat Abschnitt "))
  ) {
    srcId =
      (msg.event_type === "doc_update" || msg.event_type === "doc_delete") && rec && lastGraph.nodes.has(rec)
        ? rec
        : content.split(" hat Abschnitt ", 1)[0].trim();
    dstId = "document";
    pulseKind = "document";
  }

  if (!srcId || !dstId) return;
  const src = lastGraph.nodes.get(srcId);
  const dst = lastGraph.nodes.get(dstId);
  if (!src || !dst) return;

  const geom = edgeGeometry(src, dst, pulseKind);
  const color =
    pulseKind === "transfer"
      ? "#F4B860"
      : pulseKind === "document" || pulseKind === "human"
      ? "#3DD6A0"
      : pulseKind === "tool"
      ? "#5CC8FF"
      : getAgentColor(s);

  const svgNs = "http://www.w3.org/2000/svg";
  const dot = document.createElementNS(svgNs, "circle");
  dot.setAttribute("r", pulseKind === "direct" ? "6" : "4.8");
  dot.setAttribute("fill", color);
  dot.setAttribute("filter", "url(#pulseGlow)");
  lastPulseLayer.appendChild(dot);

  const duration = 820;
  const start = performance.now();

  const step = (now) => {
    const t = Math.min(1, (now - start) / duration);
    const eased = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
    const pt = edgePointAt(geom, eased);
    dot.setAttribute("cx", pt.x.toFixed(1));
    dot.setAttribute("cy", pt.y.toFixed(1));
    dot.setAttribute("opacity", (1 - t * 0.25).toFixed(2));
    if (t < 1) {
      const fid = window.requestAnimationFrame(step);
      activePulseFrames.add(fid);
    } else {
      dot.remove();
      const ring = document.createElementNS(svgNs, "circle");
      ring.setAttribute("cx", String(dst.x));
      ring.setAttribute("cy", String(dst.y));
      ring.setAttribute("r", "12");
      ring.setAttribute("fill", "none");
      ring.setAttribute("stroke", color);
      ring.setAttribute("stroke-width", "2.2");
      lastPulseLayer.appendChild(ring);
      const rStart = performance.now();
      const ripple = (rNow) => {
        const rt = Math.min(1, (rNow - rStart) / 380);
        ring.setAttribute("r", (14 + rt * 24).toFixed(1));
        ring.setAttribute("opacity", (1 - rt).toFixed(2));
        if (rt < 1) {
          const fid = window.requestAnimationFrame(ripple);
          activePulseFrames.add(fid);
        } else {
          ring.remove();
        }
      };
      const fid = window.requestAnimationFrame(ripple);
      activePulseFrames.add(fid);
    }
  };
  const fid = window.requestAnimationFrame(step);
  activePulseFrames.add(fid);
}

export function replayRecentPulses() {
  stopAllAnimations();
  if (!state.messages.length) return;
  const maxRound = state.networkMaxRound;
  const pool =
    maxRound != null ? state.messages.filter((m) => Number(m.round_num || 0) <= Number(maxRound)) : state.messages;
  const interesting = pool
    .filter(
      (m) =>
        m.kind !== "system" ||
        m.sender === "Tool" ||
        m.event_type === "doc_update" ||
        m.event_type === "doc_delete" ||
        m.event_type === "token_transfer" ||
        String(m.content || "").includes(" hat Abschnitt ")
    )
    .slice(-14);
  interesting.forEach((m, idx) => {
    const t = window.setTimeout(() => animateMessagePulse(m), idx * 240);
    replayTimers.push(t);
  });
}

export function clearNetworkAnimations() {
  stopAllAnimations();
}

export function bindNetworkEvents({ onSelectNode, onSelectEdge }) {
  onSelectNodeCb = onSelectNode;
  onSelectEdgeCb = onSelectEdge;

  document.querySelectorAll("[data-network-lens]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-network-lens]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.networkLens = btn.dataset.networkLens || "all";
      renderNetwork();
    });
  });

  const roundSel = $("network-round-filter");
  if (roundSel) {
    roundSel.addEventListener("change", () => {
      state.networkMaxRound = roundSel.value ? Number(roundSel.value) : null;
      renderNetwork();
    });
  }

  const replayBtn = $("btn-network-replay");
  if (replayBtn) {
    replayBtn.addEventListener("click", () => replayRecentPulses());
  }
}
