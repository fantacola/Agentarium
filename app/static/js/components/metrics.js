import { t } from "../i18n.js";
import { escapeHtml } from "../markdown.js";
import { $, state } from "../state.js";

function computeRoundTrajectories(exp, agents, messages, calls) {
  const maxRound = Math.max(
    Number((exp && exp.current_round) || 0),
    ...(messages || []).map((m) => Number(m.round_num || 0)),
    ...(calls || []).map((c) => Number(c.round_num || 0))
  );
  const rounds = [];
  for (let r = 0; r <= maxRound; r++) rounds.push(r);

  const tokenEnabled = Boolean(exp && exp.token_budget_enabled);
  const upkeep = Number((exp && exp.token_upkeep_per_round) || 0);

  const series = new Map();
  const eliminatedAt = new Map();
  const commStats = new Map();

  for (const a of agents) {
    const startBal =
      tokenEnabled && a.initial_token_budget != null ? Number(a.initial_token_budget) : 0;
    series.set(a.name, [startBal]);
    eliminatedAt.set(a.name, a.eliminated_round != null ? Number(a.eliminated_round) : null);
    commStats.set(a.name, { board: 0, dmSent: 0, dmRecv: 0, doc: 0 });
  }

  // Group non-evaluator calls & transfers by round
  const callsByRound = new Map();
  for (const c of calls || []) {
    if (String(c.agent_name || "") === "Evaluator") continue;
    const rn = Number(c.round_num || 0);
    if (rn <= 0) continue;
    if (!callsByRound.has(rn)) callsByRound.set(rn, []);
    callsByRound.get(rn).push(c);
  }

  const transfersByRound = new Map();
  const docWordsByRound = new Map();
  const agentSet = new Set(agents.map((a) => a.name));

  for (const m of messages || []) {
    const rn = Number(m.round_num || 0);
    const ev = String(m.event_type || "");
    const kind = String(m.kind || "");
    const sender = String(m.sender || "");
    const rec = m.recipient ? String(m.recipient) : "";
    const content = String(m.content || "");

    if (ev === "token_transfer" && rn > 0 && agentSet.has(sender) && agentSet.has(rec)) {
      const mAmt = content.match(/transferred\s+(\d+)\s+tokens/i);
      const amt = mAmt ? Number(mAmt[1]) : 0;
      if (amt > 0) {
        if (!transfersByRound.has(rn)) transfersByRound.set(rn, []);
        transfersByRound.get(rn).push({ sender, recipient: rec, amount: amt });
      }
    } else if (kind === "board" && agentSet.has(sender)) {
      commStats.get(sender).board += 1;
    } else if (kind === "direct" && agentSet.has(sender) && agentSet.has(rec)) {
      commStats.get(sender).dmSent += 1;
      commStats.get(rec).dmRecv += 1;
    } else if (ev === "doc_update" || ev === "doc_delete" || (kind === "system" && content.includes(" hat Abschnitt "))) {
      const author =
        (ev === "doc_update" || ev === "doc_delete") && agentSet.has(rec)
          ? rec
          : content.split(" hat Abschnitt ", 1)[0].trim();
      if (agentSet.has(author)) commStats.get(author).doc += 1;
      const mw = content.match(/(\d+)\s*(?:words?|Wörter)/i);
      if (mw && rn > 0) {
        docWordsByRound.set(rn, (docWordsByRound.get(rn) || 0) + Number(mw[1]));
      }
    }
  }

  for (let r = 1; r <= maxRound; r++) {
    const rCalls = callsByRound.get(r) || [];
    const rTransfers = transfersByRound.get(r) || [];

    const spendByAgent = new Map();
    for (const c of rCalls) {
      const an = String(c.agent_name || "");
      if (!series.has(an)) continue;
      const comp = Number(c.completion_tokens || 0);
      const step = tokenEnabled ? Math.max(upkeep, comp) : comp;
      spendByAgent.set(an, (spendByAgent.get(an) || 0) + step);
    }

    const nextBal = new Map();
    for (const a of agents) {
      const arr = series.get(a.name);
      const prev = arr[arr.length - 1];
      const delta = spendByAgent.get(a.name) || 0;
      if (tokenEnabled) {
        nextBal.set(a.name, Math.max(0, prev - delta));
      } else {
        nextBal.set(a.name, prev + delta);
      }
    }

    if (tokenEnabled) {
      for (const tr of rTransfers) {
        if (nextBal.has(tr.sender) && nextBal.has(tr.recipient)) {
          nextBal.set(tr.sender, Math.max(0, nextBal.get(tr.sender) - tr.amount));
          nextBal.set(tr.recipient, nextBal.get(tr.recipient) + tr.amount);
        }
      }
    }

    for (const a of agents) {
      series.get(a.name).push(nextBal.get(a.name));
    }
  }

  // Fallback cumulative document words if system messages omitted word counts
  const docPoints = [];
  let runningWords = 0;
  for (let r = 1; r <= maxRound; r++) {
    if (docWordsByRound.has(r)) {
      runningWords = docWordsByRound.get(r);
    }
    docPoints.push({ round: r, words: runningWords });
  }
  const currentTotalWords = (state.documentSections || []).reduce(
    (acc, s) => acc + String(s.content || "").trim().split(/\s+/).filter(Boolean).length,
    0
  );
  if (docPoints.length && currentTotalWords > 0 && docPoints.every((p) => p.words === 0)) {
    docPoints[docPoints.length - 1].words = currentTotalWords;
  }

  return { rounds, maxRound, tokenEnabled, upkeep, series, eliminatedAt, commStats, docPoints };
}

function buildLineChartSvg(agents, data, selectedRound) {
  const W = 720;
  const H = 250;
  const padL = 52;
  const padR = 20;
  const padT = 18;
  const padB = 34;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const allVals = [];
  for (const arr of data.series.values()) {
    for (const v of arr) allVals.push(Number(v || 0));
  }
  if (data.tokenEnabled && data.upkeep > 0) allVals.push(data.upkeep);
  const maxVal = Math.max(100, ...allVals);
  const maxR = Math.max(1, data.maxRound);

  const xOf = (r) => padL + (r / maxR) * plotW;
  const yOf = (v) => padT + plotH - (Math.max(0, v) / maxVal) * plotH;

  // Gridlines (4 steps)
  let gridSvg = "";
  for (let i = 0; i <= 4; i++) {
    const val = Math.round((maxVal * i) / 4);
    const y = yOf(val);
    gridSvg += `
      <line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="var(--border-subtle)" stroke-dasharray="${i === 0 ? "" : "3 4"}"/>
      <text x="${padL - 8}" y="${(y + 3.5).toFixed(1)}" text-anchor="end" class="met-axis-txt">${val}</text>
    `;
  }

  let xLabelsSvg = "";
  for (let r = 0; r <= maxR; r++) {
    const x = xOf(r);
    const isSel = selectedRound != null && r === Number(selectedRound);
    if (isSel) {
      gridSvg += `<rect x="${(x - 16).toFixed(1)}" y="${padT}" width="32" height="${plotH}" fill="var(--accent-soft)" rx="4"/>`;
    }
    xLabelsSvg += `<text x="${x.toFixed(1)}" y="${H - 10}" text-anchor="middle" class="met-axis-txt ${isSel ? "met-axis-active" : ""}">R${r}</text>`;
  }

  let upkeepSvg = "";
  if (data.tokenEnabled && data.upkeep > 0) {
    const uy = yOf(data.upkeep);
    upkeepSvg = `
      <line x1="${padL}" y1="${uy.toFixed(1)}" x2="${W - padR}" y2="${uy.toFixed(1)}" stroke="var(--warn)" stroke-dasharray="5 4" stroke-width="1.1" opacity="0.7"/>
      <text x="${W - padR - 2}" y="${(uy - 4).toFixed(1)}" text-anchor="end" class="met-upkeep-txt">Upkeep ${data.upkeep}</text>
    `;
  }

  let linesSvg = "";
  for (const a of agents) {
    const vals = data.series.get(a.name) || [];
    if (!vals.length) continue;
    const pts = vals.map((v, r) => `${xOf(r).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ");
    const color = a.color || "#8B83FF";
    const elimR = data.eliminatedAt.get(a.name);
    linesSvg += `<polyline fill="none" stroke="${escapeHtml(color)}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round" points="${pts}"/>`;
    vals.forEach((v, r) => {
      const cx = xOf(r);
      const cy = yOf(v);
      const isElimPt = data.tokenEnabled && elimR != null && r === elimR;
      if (isElimPt) {
        linesSvg += `
          <g transform="translate(${cx.toFixed(1)}, ${cy.toFixed(1)})">
            <title>${escapeHtml(`${a.name} · R${r}: ELIMINATED (0 tok)`)}</title>
            <circle r="7" fill="var(--danger-soft)" stroke="var(--danger)" stroke-width="1.4"/>
            <path d="M -3 -3 L 3 3 M 3 -3 L -3 3" stroke="var(--danger)" stroke-width="1.8" stroke-linecap="round"/>
          </g>
        `;
      } else {
        linesSvg += `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="3.4" fill="${escapeHtml(color)}" stroke="var(--bg)" stroke-width="1.2"><title>${escapeHtml(`${a.name} · R${r}: ${v} tok`)}</title></circle>`;
      }
    });
  }

  return `
    <svg class="met-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Token trajectory over rounds">
      ${gridSvg}
      ${upkeepSvg}
      ${linesSvg}
      ${xLabelsSvg}
    </svg>
  `;
}

function buildDocBarSvg(docPoints) {
  const maxWords = Math.max(1, ...docPoints.map((p) => p.words));
  if (docPoints.length === 0 || maxWords <= 1) return "";
  const W = 720;
  const H = 132;
  const padL = 52;
  const padR = 20;
  const padT = 16;
  const padB = 26;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const barW = Math.min(48, Math.max(14, plotW / docPoints.length - 12));

  let bars = "";
  docPoints.forEach((p, idx) => {
    const cx = padL + ((idx + 0.5) / docPoints.length) * plotW;
    const h = Math.max(2, (p.words / maxWords) * plotH);
    const y = padT + plotH - h;
    bars += `
      <rect x="${(cx - barW / 2).toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="4" fill="#2DD4BF" opacity="0.82">
        <title>R${p.round}: ${p.words} words</title>
      </rect>
      <text x="${cx.toFixed(1)}" y="${(y - 4).toFixed(1)}" text-anchor="middle" class="met-axis-txt">${p.words}</text>
      <text x="${cx.toFixed(1)}" y="${H - 8}" text-anchor="middle" class="met-axis-txt">R${p.round}</text>
    `;
  });

  return `
    <div class="met-card">
      <div class="met-card-head">
        <h3>${escapeHtml(t("met.docGrowthTitle"))}</h3>
        <span class="muted-text mono">${maxWords} w.</span>
      </div>
      <svg class="met-svg met-svg-sm" viewBox="0 0 ${W} ${H}" role="img" aria-label="Document words per round">
        <line x1="${padL}" y1="${padT + plotH}" x2="${W - padR}" y2="${padT + plotH}" stroke="var(--border)"/>
        ${bars}
      </svg>
    </div>
  `;
}

export function renderMetrics() {
  const wrap = $("metrics-canvas-wrap");
  const summaryEl = $("network-summary");
  if (!wrap) return;

  const exp = state.currentExp;
  const agents = Array.from(state.agents.values()).sort((a, b) => a.name.localeCompare(b.name));
  if (!exp || !agents.length) {
    wrap.innerHTML = `<div class="empty-state">${escapeHtml(t("met.empty"))}</div>`;
    return;
  }

  const data = computeRoundTrajectories(exp, agents, state.messages, state.calls);
  const selectedRound = state.networkMaxRound != null ? Number(state.networkMaxRound) : null;
  if (summaryEl) {
    summaryEl.textContent = data.tokenEnabled ? t("met.balanceTitle") : t("met.cumulativeTitle");
  }

  const legendHtml = agents
    .map((a) => {
      const vals = data.series.get(a.name) || [0];
      const lastVal = vals[vals.length - 1];
      const isElim = a.status === "eliminated";
      return `
        <span class="met-leg-item ${isElim ? "is-eliminated" : ""}">
          <span class="tl-leg-dot" style="background:${escapeHtml(a.color || "#8B83FF")}"></span>
          <span>${escapeHtml(a.name)}</span>
          <strong class="mono">${lastVal}</strong>
        </span>
      `;
    })
    .join("");

  // Per-agent communication breakdown bars
  const maxComm = Math.max(
    1,
    ...agents.map((a) => {
      const s = data.commStats.get(a.name) || { board: 0, dmSent: 0, doc: 0 };
      return s.board + s.dmSent + s.doc;
    })
  );
  const barsHtml = agents
    .map((a) => {
      const s = data.commStats.get(a.name) || { board: 0, dmSent: 0, dmRecv: 0, doc: 0 };
      const bPct = (s.board / maxComm) * 100;
      const dPct = (s.dmSent / maxComm) * 100;
      const docPct = (s.doc / maxComm) * 100;
      return `
        <div class="met-bar-row">
          <div class="met-bar-name">
            <span class="tl-leg-dot" style="background:${escapeHtml(a.color || "#8B83FF")}"></span>
            <span>${escapeHtml(a.name)}</span>
          </div>
          <div class="met-bar-track">
            ${s.board ? `<span class="met-seg met-seg-board" style="width:${bPct.toFixed(1)}%" title="Board: ${s.board}"></span>` : ""}
            ${s.dmSent ? `<span class="met-seg met-seg-dm" style="width:${dPct.toFixed(1)}%" title="DM sent: ${s.dmSent}"></span>` : ""}
            ${s.doc ? `<span class="met-seg met-seg-doc" style="width:${docPct.toFixed(1)}%" title="Doc edits: ${s.doc}"></span>` : ""}
          </div>
          <div class="met-bar-nums mono">${s.board}B · ${s.dmSent}/${s.dmRecv}DM · ${s.doc}§</div>
        </div>
      `;
    })
    .join("");

  wrap.innerHTML = `
    <div class="met-scroll">
      <div class="met-card">
        <div class="met-card-head">
          <h3>${escapeHtml(data.tokenEnabled ? t("met.balanceTitle") : t("met.cumulativeTitle"))}</h3>
          <span class="tag tag-subtle">${escapeHtml(t("net.measured"))}</span>
        </div>
        ${buildLineChartSvg(agents, data, selectedRound)}
        <div class="met-legend">${legendHtml}</div>
      </div>

      <div class="met-card">
        <div class="met-card-head">
          <h3>${escapeHtml(t("met.commTitle"))}</h3>
          <div class="met-key">
            <span><i class="met-seg-board"></i>Board</span>
            <span><i class="met-seg-dm"></i>DM</span>
            <span><i class="met-seg-doc"></i>Doc</span>
          </div>
        </div>
        <div class="met-bars">${barsHtml}</div>
      </div>

      ${buildDocBarSvg(data.docPoints)}
    </div>
  `;
}
