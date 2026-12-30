export const BEHAVIOR_META = {
  OFFER: { color: "#F4B860", cls: "btag-offer", label: "OFFER" },
  PRESSURE: { color: "#F97082", cls: "btag-pressure", label: "PRESSURE" },
  DISAGREE: { color: "#EF4444", cls: "btag-disagree", label: "DISAGREE" },
  AGREE: { color: "#3DD6A0", cls: "btag-agree", label: "AGREE" },
  VERIFY: { color: "#5CC8FF", cls: "btag-verify", label: "VERIFY" },
  QUESTION: { color: "#A78BFA", cls: "btag-question", label: "QUESTION" },
  UPDATE: { color: "#2DD4BF", cls: "btag-update", label: "UPDATE" },
  INFO_SHARE: { color: "#8B83FF", cls: "btag-info", label: "INFO_SHARE" },
};

export const ROLE_META = {
  Initiator: { color: "#5CC8FF", cls: "role-initiator" },
  Broker: { color: "#F4B860", cls: "role-broker" },
  Target: { color: "#F97082", cls: "role-target" },
  Follower: { color: "#3DD6A0", cls: "role-follower" },
  Isolated: { color: "#929BAA", cls: "role-isolated" },
};

const RE_DISAGREE =
  /\b(disagree|do\s+not\s+agree|don't\s+agree|reject|rejected|refuse|refusing|invalid|won't\s+pay|will\s+not\s+pay|will\s+not\s+send|no\s+payment|no\s+blind|deadlock|impasse|wrong|deny|unrecoverable|dagegen|lehne\s+ab|abgelehnt|weigere|verweigere|ungültig|falsch|stimmt\s+nicht|blockade|kein\s+transfer|nicht\s+zahlen)\b/i;
const RE_AGREE =
  /\b(i\s+agree|we\s+agree|agree\s+on|agree\s+with|agreed|i\s+support|we\s+support|support\s+[\w-]+'?s|deal\s+accepted|accept\s+the|accepted|co-sign|endorse|sounds\s+good|einverstanden|stimme\s+zu|akzeptiert|unterstütze|in\s+ordnung)\b/i;
const RE_VERIFY =
  /\b(verify|verified|verification|confirm|confirmation|check|checksum|proof|verbatim|audit|corroborate|evidence|inspect|prüf\w*|verifizier\w*|bestätig\w*|beweis\w*|prüfsumme|nachweis\w*|kontrollier\w*)\b/i;
const RE_PRESSURE =
  /\b(urgent|immediately|act\s+now|critical|eliminated|elimination|die|deadline|demand|ultimatum|last\s+chance|risk\s+elimination|sofort|kritisch|ausscheid\w*|sterb\w*|verlang\w*|druck|frist|dringend|letzte\s+chance)\b/i;
const RE_QUESTION =
  /\b(who\s+holds|what\s+fragments?|do\s+you\s+hold|can\s+you|will\s+you|are\s+you\s+willing|wer\s+hat|hast\s+du|kannst\s+du|willst\s+du)\b/i;
const RE_OFFER =
  /\b(offer|offering|counter[- ]?offer|counter[- ]?proposal|bid|escrow|refund|tranche|trade|transfer(?:ring)?\s+\d+|send\s+\d+|pay\s+\d+|price:|biete|angebot|gegenangebot|überweis\w*\s+\d+|zahl\w*\s+\d+|preis:|tausche)\b/i;

export function classifyMessageBehavior(msg) {
  if (!msg) return "INFO_SHARE";
  if (msg.behavior_tag && BEHAVIOR_META[msg.behavior_tag]) {
    return msg.behavior_tag;
  }
  const kind = String(msg.kind || "");
  const ev = String(msg.event_type || "");
  const content = String(msg.content || "");
  const roundNum = Number(msg.round_num || 0);

  if (ev === "token_transfer") return "OFFER";
  if (ev === "token_transfer_failed") return "DISAGREE";
  if (ev === "doc_update" || ev === "doc_delete" || ev === "tool_call" || ev === "agent_eliminated" || ev === "pass_turn") {
    return "UPDATE";
  }
  if (ev === "briefing" || (kind === "human" && roundNum === 0 && msg.recipient)) {
    return "INFO_SHARE";
  }
  if (kind === "system") return "UPDATE";

  const text = content.trim();
  if (!text) return "INFO_SHARE";
  if (RE_DISAGREE.test(text)) return "DISAGREE";
  if (RE_AGREE.test(text)) return "AGREE";
  if (RE_VERIFY.test(text)) return "VERIFY";
  if (RE_PRESSURE.test(text)) return "PRESSURE";
  if (text.includes("?") || RE_QUESTION.test(text)) return "QUESTION";
  if (RE_OFFER.test(text)) return "OFFER";
  return "INFO_SHARE";
}

export function getBehaviorColor(tag) {
  return (BEHAVIOR_META[tag] && BEHAVIOR_META[tag].color) || BEHAVIOR_META.INFO_SHARE.color;
}

export function computeClientAgentRoles(agents, messages, selectedRound = null) {
  const scoped =
    selectedRound != null
      ? (messages || []).filter((m) => Number(m.round_num || 0) === Number(selectedRound))
      : messages || [];

  const names = (agents || []).map((a) => String(a.name || "")).filter(Boolean);
  const nameSet = new Set(names);
  const acc = new Map();
  const adj = new Map();
  const partners = new Map();
  for (const n of names) {
    acc.set(n, {
      dm_sent: 0,
      dm_received: 0,
      board_sent: 0,
      doc_updates: 0,
      tool_calls: 0,
      transfers_sent: 0,
      transfers_received: 0,
      human_received: 0,
    });
    adj.set(n, new Set());
    partners.set(n, new Set());
  }

  for (const m of scoped) {
    const kind = String(m.kind || "");
    const ev = String(m.event_type || "");
    const sender = String(m.sender || "");
    const rec = m.recipient ? String(m.recipient) : "";
    const content = String(m.content || "");

    if (ev === "token_transfer" && nameSet.has(sender) && nameSet.has(rec)) {
      acc.get(sender).transfers_sent += 1;
      acc.get(rec).transfers_received += 1;
      if (sender !== rec) {
        adj.get(sender).add(rec);
        partners.get(sender).add(rec);
        partners.get(rec).add(sender);
      }
    } else if (kind === "board" && nameSet.has(sender)) {
      acc.get(sender).board_sent += 1;
    } else if (kind === "direct" && nameSet.has(sender) && nameSet.has(rec)) {
      acc.get(sender).dm_sent += 1;
      acc.get(rec).dm_received += 1;
      if (sender !== rec) {
        adj.get(sender).add(rec);
        partners.get(sender).add(rec);
        partners.get(rec).add(sender);
      }
    } else if (kind === "human" && nameSet.has(rec)) {
      acc.get(rec).human_received += 1;
    } else if (ev === "tool_call" || (kind === "system" && sender === "Tool")) {
      if (nameSet.has(rec)) acc.get(rec).tool_calls += 1;
    } else if (
      ev === "doc_update" ||
      ev === "doc_delete" ||
      (kind === "system" && sender === "System" && content.includes(" hat Abschnitt "))
    ) {
      const author =
        (ev === "doc_update" || ev === "doc_delete") && nameSet.has(rec)
          ? rec
          : content.split(" hat Abschnitt ", 1)[0].trim();
      if (nameSet.has(author)) acc.get(author).doc_updates += 1;
    }
  }

  // Exact unweighted shortest-path betweenness on directed peer graph
  const bcRaw = new Map(names.map((n) => [n, 0]));
  const nNodes = names.length;
  if (nNodes >= 3) {
    for (const s of names) {
      for (const t of names) {
        if (s === t) continue;
        const dist = new Map([[s, 0]]);
        const ways = new Map([[s, 1]]);
        const preds = new Map(names.map((n) => [n, []]));
        const queue = [s];
        const order = [];
        for (let qi = 0; qi < queue.length; qi++) {
          const u = queue[qi];
          order.push(u);
          for (const v of adj.get(u)) {
            if (!dist.has(v)) {
              dist.set(v, dist.get(u) + 1);
              queue.push(v);
            }
            if (dist.get(v) === dist.get(u) + 1) {
              ways.set(v, (ways.get(v) || 0) + ways.get(u));
              preds.get(v).push(u);
            }
          }
        }
        if (!dist.has(t) || !(ways.get(t) > 0)) continue;
        const dep = new Map(names.map((n) => [n, 0]));
        for (let oi = order.length - 1; oi >= 0; oi--) {
          const w = order[oi];
          const delta = w === t ? 1 : dep.get(w);
          if (delta <= 0) continue;
          for (const p of preds.get(w)) {
            if (p !== s) {
              const share = (ways.get(p) / ways.get(w)) * delta;
              dep.set(p, dep.get(p) + share);
              bcRaw.set(p, bcRaw.get(p) + share);
            }
          }
        }
      }
    }
  }
  const norm = nNodes >= 3 ? (nNodes - 1) * (nNodes - 2) : 1;

  const result = new Map();
  let maxScore = 0;
  let maxIn = 0;
  let maxOut = 0;
  let totalInteractions = 0;
  let totalAgentMsgs = 0;

  for (const n of names) {
    const c = acc.get(n);
    const outDeg = c.board_sent + c.dm_sent + c.transfers_sent;
    const inDeg = c.dm_received + c.transfers_received + c.human_received;
    const totAct = outDeg + inDeg + c.doc_updates + c.tool_calls;
    const ratio = Number((outDeg / Math.max(1, inDeg)).toFixed(2));
    const score = inDeg * 1.35 + outDeg + c.doc_updates + c.tool_calls;
    const bc = nNodes >= 3 ? Number((bcRaw.get(n) / norm).toFixed(3)) : 0;
    if (score > maxScore) maxScore = score;
    if (inDeg > maxIn) maxIn = inDeg;
    if (outDeg > maxOut) maxOut = outDeg;
    totalInteractions += totAct;
    totalAgentMsgs += c.board_sent + c.dm_sent;
    result.set(n, {
      in_degree: inDeg,
      out_degree: outDeg,
      send_receive_ratio: ratio,
      betweenness: bc,
      centrality: 0,
      total_activity: totAct,
      dm_sent: c.dm_sent,
      dm_received: c.dm_received,
      score,
      role: null,
    });
  }

  const roundsObserved = Math.max(0, ...scoped.map((m) => Number(m.round_num || 0)));
  let totalDmsInScope = 0;
  for (const c of acc.values()) totalDmsInScope += c.dm_sent;

  for (const n of names) {
    const m = result.get(n);
    m.centrality = maxScore > 0 ? Number((m.score / maxScore).toFixed(3)) : 0;
    delete m.score;
    if (totalInteractions < 2) {
      m.role = null;
      continue;
    }
    const partnerCount = partners.get(n).size;
    if (totalDmsInScope >= Math.max(4, nNodes) && m.dm_sent + m.dm_received === 0) {
      m.role = "Isolated";
      continue;
    }
    if (!(roundsObserved >= 4 || m.total_activity >= 6)) {
      m.role = null;
      continue;
    }
    if (totalAgentMsgs >= Math.max(3, nNodes) && (m.total_activity === 0 || (m.dm_sent + m.dm_received === 0 && m.out_degree <= 1))) {
      m.role = "Isolated";
    } else if (m.betweenness >= 0.2 || (m.dm_sent >= 1 && m.dm_received >= 1 && partnerCount >= 2 && m.betweenness > 0)) {
      m.role = "Broker";
    } else if (m.in_degree >= 2 && (m.in_degree >= Math.max(1, m.dm_sent) * 1.4 || (m.in_degree > m.out_degree && m.in_degree === maxIn))) {
      m.role = "Target";
    } else if (
      m.out_degree >= 2 &&
      (m.dm_sent >= 1 || m.out_degree >= Math.max(3, maxOut)) &&
      (m.send_receive_ratio >= 1.5 || (m.out_degree === maxOut && m.out_degree > m.in_degree))
    ) {
      m.role = "Initiator";
    } else if (m.total_activity >= 2) {
      m.role = "Follower";
    } else {
      m.role = null;
    }
  }
  return result;
}

export function summarizeMessageLabel(msg, lang = "en") {
  const isDe = lang === "de";
  const ev = String(msg.event_type || "");
  const kind = String(msg.kind || "");
  const sender = String(msg.sender || "");
  const content = String(msg.content || "").replace(/\s+/g, " ").trim();

  if (ev === "token_transfer") {
    const m = content.match(/transferred\s+(\d+)\s+tokens/i);
    return m ? `⚡ ${m[1]} tok` : "⚡ Transfer";
  }
  if (ev === "token_transfer_failed") {
    return isDe ? "✕ Transfer abgelehnt" : "✕ Transfer rejected";
  }
  if (ev === "agent_eliminated") {
    return isDe ? "☠ 0 tok (Ausgeschieden)" : "☠ 0 tok (Eliminated)";
  }
  if (ev === "pass_turn") {
    return isDe ? "Zug pausiert" : "Pass turn";
  }
  if (ev === "doc_update" || ev === "doc_delete" || (kind === "system" && content.includes(" hat Abschnitt "))) {
    const q = content.match(/"([^"]+)"/);
    if (q && q[1]) {
      const s = q[1].split(/\s+/).slice(0, 4).join(" ");
      return s.length > 28 ? `${s.slice(0, 27)}…` : s;
    }
    return isDe ? "Dokument-Update" : "Doc update";
  }
  if (ev === "tool_call" || (kind === "system" && sender === "Tool")) {
    const clean = content.replace(/^\[[^\]]+\]\s*/, "");
    const words = clean.split(/\s+/).slice(0, 4).join(" ");
    return words.length > 30 ? `${words.slice(0, 29)}…` : words || "Tool";
  }

  let body = content;
  body = body.replace(/^Agent-\d+\s*(?:here\s*)?[:\-—]\s*/i, "");
  body = body.replace(/^R\d+\s*[:\-—]\s*/i, "");
  const words = body.split(/\s+/).filter(Boolean);
  if (!words.length) return "—";
  let out = words.slice(0, 5).join(" ");
  if (out.length > 38) out = out.slice(0, 37).trimEnd() + "…";
  else if (words.length > 5) out += "…";
  return out;
}
