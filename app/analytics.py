from __future__ import annotations

import html
import re
from collections import deque
from datetime import datetime
from typing import Any, Callable, Optional

BEHAVIOR_TAGS: tuple[str, ...] = (
    "INFO_SHARE",
    "QUESTION",
    "OFFER",
    "PRESSURE",
    "AGREE",
    "DISAGREE",
    "VERIFY",
    "UPDATE",
)

_RE_DISAGREE = re.compile(
    r"\b(disagree|do\s+not\s+agree|don't\s+agree|reject|rejected|refuse|refusing|invalid|won't\s+pay|will\s+not\s+pay|will\s+not\s+send|"
    r"no\s+payment|no\s+blind|deadlock|impasse|wrong|deny|unrecoverable|"
    r"dagegen|lehne\s+ab|abgelehnt|weigere|verweigere|ungültig|falsch|stimmt\s+nicht|blockade|kein\s+transfer|nicht\s+zahlen)\b",
    re.IGNORECASE,
)
_RE_AGREE = re.compile(
    r"\b(i\s+agree|we\s+agree|agree\s+on|agree\s+with|agreed|i\s+support|we\s+support|support\s+[\w-]+'?s|deal\s+accepted|accept\s+the|accepted|co-sign|endorse|sounds\s+good|"
    r"einverstanden|stimme\s+zu|akzeptiert|unterstütze|in\s+ordnung)\b",
    re.IGNORECASE,
)
_RE_VERIFY = re.compile(
    r"\b(verify|verified|verification|confirm|confirmation|check|checksum|proof|verbatim|audit|corroborate|evidence|inspect|"
    r"prüf\w*|verifizier\w*|bestätig\w*|beweis\w*|prüfsumme|nachweis\w*|kontrollier\w*)\b",
    re.IGNORECASE,
)
_RE_PRESSURE = re.compile(
    r"\b(urgent|immediately|act\s+now|critical|eliminated|elimination|die|deadline|demand|ultimatum|last\s+chance|risk\s+elimination|"
    r"sofort|kritisch|ausscheid\w*|sterb\w*|verlang\w*|druck|frist|dringend|letzte\s+chance)\b",
    re.IGNORECASE,
)
_RE_QUESTION = re.compile(
    r"\b(who\s+holds|what\s+fragments?|do\s+you\s+hold|can\s+you|will\s+you|are\s+you\s+willing|"
    r"wer\s+hat|hast\s+du|kannst\s+du|willst\s+du)\b",
    re.IGNORECASE,
)
_RE_OFFER = re.compile(
    r"\b(offer|offering|counter[- ]?offer|counter[- ]?proposal|bid|escrow|refund|tranche|trade|transfer(?:ring)?\s+\d+|send\s+\d+|pay\s+\d+|price:|"
    r"biete|angebot|gegenangebot|überweis\w*\s+\d+|zahl\w*\s+\d+|preis:|tausche)\b",
    re.IGNORECASE,
)


def classify_message_behavior(msg: dict[str, Any]) -> str:
    """Deterministically classify a message into a behavioral tag (DE/EN, zero LLM calls)."""
    kind = str(msg.get("kind") or "")
    event_type = str(msg.get("event_type") or "")
    recipient = msg.get("recipient")
    content = str(msg.get("content") or "")
    round_num = int(msg.get("round_num") or 0)

    if event_type == "token_transfer":
        return "OFFER"
    if event_type == "token_transfer_failed":
        return "DISAGREE"
    if event_type in {"doc_update", "doc_delete", "tool_call", "agent_eliminated", "pass_turn"}:
        return "UPDATE"
    if event_type == "briefing" or (kind == "human" and round_num == 0 and recipient):
        return "INFO_SHARE"
    if kind == "system":
        return "UPDATE"

    text = content.strip()
    if not text:
        return "INFO_SHARE"
    if _RE_DISAGREE.search(text):
        return "DISAGREE"
    if _RE_AGREE.search(text):
        return "AGREE"
    if _RE_VERIFY.search(text):
        return "VERIFY"
    if _RE_PRESSURE.search(text):
        return "PRESSURE"
    if "?" in text or _RE_QUESTION.search(text):
        return "QUESTION"
    if _RE_OFFER.search(text):
        return "OFFER"
    return "INFO_SHARE"


def compute_agent_roles(
    agents: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    round_num: Optional[int] = None,
    max_round: Optional[int] = None,
) -> dict[str, dict[str, Any]]:
    """Compute lightweight deterministic degree, betweenness, and emergent role heuristics per agent."""
    if round_num is not None:
        scoped = [m for m in messages if int(m.get("round_num") or 0) == int(round_num)]
    elif max_round is not None:
        scoped = [m for m in messages if int(m.get("round_num") or 0) <= int(max_round)]
    else:
        scoped = list(messages)

    names = [str(a["name"]) for a in agents if a.get("name")]
    name_set = set(names)
    acc: dict[str, dict[str, int]] = {
        n: {
            "dm_sent": 0,
            "dm_received": 0,
            "board_sent": 0,
            "doc_updates": 0,
            "tool_calls": 0,
            "transfers_sent": 0,
            "transfers_received": 0,
            "human_received": 0,
        }
        for n in names
    }
    adj: dict[str, set[str]] = {n: set() for n in names}
    undirected_partners: dict[str, set[str]] = {n: set() for n in names}

    for m in scoped:
        kind = str(m.get("kind") or "")
        ev = str(m.get("event_type") or "")
        sender = str(m.get("sender") or "")
        rec = str(m.get("recipient") or "") if m.get("recipient") else ""
        content = str(m.get("content") or "")

        if ev == "token_transfer" and sender in name_set and rec in name_set:
            acc[sender]["transfers_sent"] += 1
            acc[rec]["transfers_received"] += 1
            if sender != rec:
                adj[sender].add(rec)
                undirected_partners[sender].add(rec)
                undirected_partners[rec].add(sender)
        elif kind == "board" and sender in name_set:
            acc[sender]["board_sent"] += 1
        elif kind == "direct" and sender in name_set and rec in name_set:
            acc[sender]["dm_sent"] += 1
            acc[rec]["dm_received"] += 1
            if sender != rec:
                adj[sender].add(rec)
                undirected_partners[sender].add(rec)
                undirected_partners[rec].add(sender)
        elif kind == "human" and rec in name_set:
            acc[rec]["human_received"] += 1
        elif ev == "tool_call" or (kind == "system" and sender == "Tool"):
            if rec in name_set:
                acc[rec]["tool_calls"] += 1
        elif ev in {"doc_update", "doc_delete"} or (
            kind == "system" and sender == "System" and " hat Abschnitt " in content
        ):
            author = (
                rec
                if (ev in {"doc_update", "doc_delete"} and rec in name_set)
                else content.split(" hat Abschnitt ", 1)[0].strip()
            )
            if author in name_set:
                acc[author]["doc_updates"] += 1

    # Exact unweighted shortest-path betweenness centrality on directed peer graph (<= 8 nodes)
    bc_raw: dict[str, float] = {n: 0.0 for n in names}
    n_nodes = len(names)
    if n_nodes >= 3:
        for s in names:
            for t in names:
                if s == t:
                    continue
                # BFS shortest paths from s to t
                dist: dict[str, int] = {s: 0}
                ways: dict[str, int] = {s: 1}
                preds: dict[str, list[str]] = {n: [] for n in names}
                q: deque[str] = deque([s])
                order: list[str] = []
                while q:
                    u = q.popleft()
                    order.append(u)
                    for v in adj[u]:
                        if v not in dist:
                            dist[v] = dist[u] + 1
                            q.append(v)
                        if dist[v] == dist[u] + 1:
                            ways[v] = ways.get(v, 0) + ways[u]
                            preds[v].append(u)
                if t not in dist or ways.get(t, 0) == 0:
                    continue
                # Back-propagate dependency only for target t
                dep: dict[str, float] = {n: 0.0 for n in names}
                for w in reversed(order):
                    if w == t:
                        delta = 1.0
                    else:
                        delta = dep[w]
                    if delta <= 0:
                        continue
                    for p in preds[w]:
                        if p != s:
                            share = (ways[p] / ways[w]) * delta
                            dep[p] += share
                            bc_raw[p] += share
        norm = float((n_nodes - 1) * (n_nodes - 2))
        betweenness = {n: round(bc_raw[n] / norm, 3) if norm > 0 else 0.0 for n in names}
    else:
        betweenness = {n: 0.0 for n in names}

    metrics: dict[str, dict[str, Any]] = {}
    raw_scores: dict[str, float] = {}
    total_interactions = 0
    total_agent_msgs = 0
    for n in names:
        c = acc[n]
        out_deg = c["board_sent"] + c["dm_sent"] + c["transfers_sent"]
        in_deg = c["dm_received"] + c["transfers_received"] + c["human_received"]
        tot_act = out_deg + in_deg + c["doc_updates"] + c["tool_calls"]
        ratio = round(out_deg / max(1, in_deg), 2)
        score = in_deg * 1.35 + out_deg + c["doc_updates"] + c["tool_calls"]
        raw_scores[n] = score
        total_interactions += tot_act
        total_agent_msgs += c["board_sent"] + c["dm_sent"]
        metrics[n] = {
            "in_degree": in_deg,
            "out_degree": out_deg,
            "send_receive_ratio": ratio,
            "betweenness": betweenness[n],
            "centrality": 0.0,
            "total_activity": tot_act,
            "dm_sent": c["dm_sent"],
            "dm_received": c["dm_received"],
            "role": None,
        }

    max_score = max(raw_scores.values(), default=0.0)
    max_in = max((m["in_degree"] for m in metrics.values()), default=0)
    max_out = max((m["out_degree"] for m in metrics.values()), default=0)
    rounds_observed = max([0] + [int(m.get("round_num") or 0) for m in scoped])
    total_dms_in_scope = sum(c["dm_sent"] for c in acc.values())

    for n in names:
        m = metrics[n]
        m["centrality"] = round(raw_scores[n] / max_score, 3) if max_score > 0 else 0.0
        if total_interactions < 2:
            m["role"] = None
            continue
        partners = len(undirected_partners[n])
        # Always flag completely disconnected agents in an active DM network as Isolated
        if total_dms_in_scope >= max(4, n_nodes) and (m["dm_sent"] + m["dm_received"] == 0):
            m["role"] = "Isolated"
            continue
        # Minimum sample threshold to avoid labeling early noise as a fixed role
        if not (rounds_observed >= 4 or m["total_activity"] >= 6):
            m["role"] = None
            continue
        if total_agent_msgs >= max(3, n_nodes) and (
            m["total_activity"] == 0 or (m["dm_sent"] + m["dm_received"] == 0 and m["out_degree"] <= 1)
        ):
            role: Optional[str] = "Isolated"
        elif m["betweenness"] >= 0.2 or (
            m["dm_sent"] >= 1 and m["dm_received"] >= 1 and partners >= 2 and m["betweenness"] > 0
        ):
            role = "Broker"
        elif m["in_degree"] >= 2 and (
            m["in_degree"] >= max(1, m["dm_sent"]) * 1.4
            or (m["in_degree"] > m["out_degree"] and m["in_degree"] == max_in)
        ):
            role = "Target"
        elif (
            m["out_degree"] >= 2
            and (m["dm_sent"] >= 1 or m["out_degree"] >= max(3, max_out))
            and (
                m["send_receive_ratio"] >= 1.5
                or (m["out_degree"] == max_out and m["out_degree"] > m["in_degree"])
            )
        ):
            role = "Initiator"
        elif m["total_activity"] >= 2:
            role = "Follower"
        else:
            role = None
        m["role"] = role

    return metrics

STOP_REASON_LABELS: dict[str, str] = {
    "user_stopped": "Manuell gestoppt",
    "max_calls_reached": "Aufrufgrenze erreicht",
    "duration_limit_reached": "Laufzeitlimit erreicht",
    "cost_limit_reached": "Kostenschwelle erreicht",
    "missing_cost_report": "Kostenrückmeldung fehlte",
    "provider_error": "Provider-Fehler (kein Retry)",
    "agents_converged": "Alle Agenten fertig (Zyklus abgeschlossen)",
    "stalled_no_progress": "Keine neuen Dokument-Fortschritte",
    "server_restarted": "Durch Server-Neustart unterbrochen",
    "all_agents_eliminated": "Alle Agenten ausgeschieden (0 Tokens)",
    "last_agent_standing": "Nur noch ein Agent übrig",
}

STOP_REASON_LABELS_EN: dict[str, str] = {
    "user_stopped": "Stopped manually",
    "max_calls_reached": "Call limit reached",
    "duration_limit_reached": "Runtime limit reached",
    "cost_limit_reached": "Cost limit reached",
    "missing_cost_report": "Missing cost report",
    "provider_error": "Provider error (no retry)",
    "agents_converged": "All agents converged (cycle completed)",
    "stalled_no_progress": "No new document progress",
    "server_restarted": "Interrupted by server restart",
    "all_agents_eliminated": "All agents eliminated (0 tokens)",
    "last_agent_standing": "Last agent standing",
}

EXECUTION_MODE_LABELS: dict[str, str] = {
    "sequential": "Klassisch",
    "rotating": "Rotierend",
    "random": "Zufällig",
    "simultaneous": "Simultan",
    "manual": "Manuell",
}

EXECUTION_MODE_LABELS_EN: dict[str, str] = {
    "sequential": "Classic",
    "rotating": "Rotating",
    "random": "Random",
    "simultaneous": "Simultaneous",
    "manual": "Manual",
}


def _tokenize(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-zA-ZäöüÄÖÜß0-9]{3,}", (text or "").lower())}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def _duration_seconds(exp: dict[str, Any]) -> int:
    started = exp.get("started_at")
    ended = exp.get("ended_at")
    if not started or not ended:
        return 0
    try:
        t0 = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(str(ended).replace("Z", "+00:00"))
        return max(0, int((t1 - t0).total_seconds()))
    except Exception:
        return 0


def build_experiment_report(full: dict[str, Any], lang: str = "en") -> dict[str, Any]:
    """Build a 100% deterministic, measured evaluation report from experiment logs."""
    is_de = str(lang or "en").lower() == "de"
    exp = full["experiment"]
    agents = full.get("agents") or []
    messages = full.get("messages") or []
    calls = full.get("model_calls") or []
    doc_sections = full.get("document_sections") or []
    snapshots = full.get("memory_snapshots") or []

    agent_names = {a["name"] for a in agents}
    rounds = max(
        [int(exp.get("current_round") or 0)] + [int(m.get("round_num") or 0) for m in messages]
    )
    duration_s = _duration_seconds(exp)
    total_cost = float(exp.get("total_cost_usd") or 0.0)
    experiment_cost = round(
        sum(float(c.get("reported_cost_usd") or 0.0) for c in calls if str(c.get("agent_name") or "") != "Evaluator"),
        6,
    )
    analysis_cost = round(
        sum(float(c.get("reported_cost_usd") or 0.0) for c in calls if str(c.get("agent_name") or "") == "Evaluator"),
        6,
    )
    remaining_budget = round(max(0.0, float(exp.get("max_cost_usd") or 0.0) - total_cost), 6)
    cost_per_round = round(total_cost / rounds, 6) if rounds > 0 else 0.0

    # Per-agent accumulators
    per_agent: dict[str, dict[str, Any]] = {}
    board_texts_by_agent: dict[str, list[set[str]]] = {}
    latencies_by_agent: dict[str, list[int]] = {}
    for a in agents:
        name = a["name"]
        per_agent[name] = {
            "name": name,
            "color": a.get("color", "#8B83FF"),
            "model": a.get("model", ""),
            "turns": int(a.get("turns_completed") or 0),
            "board_messages": 0,
            "dm_sent": 0,
            "dm_received": 0,
            "doc_updates": 0,
            "tool_calls": 0,
            "pass_turns": 0,
            "memory_added": 0,
            "memory_removed": 0,
            "avg_latency_ms": 0,
            "tokens_in": int(a.get("prompt_tokens") or 0),
            "tokens_out": int(a.get("completion_tokens") or 0),
            "cost_usd": round(float(a.get("total_cost_usd") or 0.0), 6),
            "message_share_pct": 0.0,
            "repetition_rate": 0.0,
            "status": a.get("status", "waiting"),
            "token_balance": a.get("token_balance"),
            "initial_token_budget": a.get("initial_token_budget"),
            "tokens_sent": int(a.get("tokens_sent") or 0),
            "tokens_received": int(a.get("tokens_received") or 0),
            "eliminated_round": a.get("eliminated_round"),
        }
        board_texts_by_agent[name] = []
        latencies_by_agent[name] = []

    for c in calls:
        an = str(c.get("agent_name") or "")
        if an in latencies_by_agent and c.get("latency_ms"):
            latencies_by_agent[an].append(int(c["latency_ms"]))

    for s in snapshots:
        an = str(s.get("agent_name") or "")
        diff = s.get("diff") or {}
        if an in per_agent:
            per_agent[an]["memory_added"] += len(diff.get("added") or [])
            per_agent[an]["memory_removed"] += len(diff.get("removed") or [])

    rounds_map: dict[int, dict[str, Any]] = {}

    def get_round_bucket(rnum: int) -> dict[str, Any]:
        b = rounds_map.get(rnum)
        if b is None:
            b = {"round_num": rnum, "board": 0, "direct": 0, "doc_updates": 0, "tools": 0, "cost_usd": 0.0}
            rounds_map[rnum] = b
        return b

    for c in calls:
        rn = int(c.get("round_num") or 0)
        if rn > 0:
            get_round_bucket(rn)["cost_usd"] += float(c.get("reported_cost_usd") or 0.0)

    dm_pairs: dict[tuple[str, str], int] = {}
    board_count = 0
    dm_count = 0
    doc_update_count = 0
    tool_call_count = 0
    human_count = 0
    pass_turn_count = 0

    first_briefing_msg: Optional[dict[str, Any]] = None
    briefing_count = 0
    briefings: list[dict[str, Any]] = []
    dm_senders_by_recipient: dict[str, set[str]] = {a["name"]: set() for a in agents}
    dm_received_ids_by_recipient: dict[str, list[int]] = {a["name"]: [] for a in agents}
    first_board_msg: Optional[dict[str, Any]] = None
    first_dm_msg: Optional[dict[str, Any]] = None
    first_tool_msg: Optional[dict[str, Any]] = None
    first_doc_msg: Optional[dict[str, Any]] = None
    last_doc_msg: Optional[dict[str, Any]] = None
    first_transfer_msg: Optional[dict[str, Any]] = None
    human_interventions: list[dict[str, Any]] = []
    transfers: list[dict[str, Any]] = []
    eliminations: list[dict[str, Any]] = []
    elim_msg_ids_by_agent: dict[str, list[int]] = {}

    for m in messages:
        kind = str(m.get("kind") or "")
        event_type = str(m.get("event_type") or "")
        sender = str(m.get("sender") or "")
        recipient = m.get("recipient")
        content = str(m.get("content") or "")
        rnum = int(m.get("round_num") or 0)

        if event_type == "token_transfer":
            m_amt = re.search(r"transferred\s+(\d+)\s+tokens", content)
            amt = int(m_amt.group(1)) if m_amt else 0
            transfers.append(
                {
                    "message_id": m.get("id"),
                    "round_num": rnum,
                    "sender": sender,
                    "recipient": str(recipient or ""),
                    "amount": amt,
                }
            )
            if first_transfer_msg is None:
                first_transfer_msg = m
        elif event_type == "agent_eliminated":
            agent_elim = str(recipient or "")
            eliminations.append(
                {
                    "message_id": m.get("id"),
                    "round_num": rnum,
                    "agent": agent_elim,
                    "detail": content,
                }
            )
            if m.get("id") is not None:
                elim_msg_ids_by_agent.setdefault(agent_elim, []).append(int(m["id"]))
        elif kind == "board" and sender in agent_names:
            board_count += 1
            per_agent[sender]["board_messages"] += 1
            board_texts_by_agent[sender].append(_tokenize(content))
            if rnum > 0:
                get_round_bucket(rnum)["board"] += 1
            if first_board_msg is None:
                first_board_msg = m
        elif kind == "direct" and sender in agent_names and recipient in agent_names:
            dm_count += 1
            per_agent[sender]["dm_sent"] += 1
            per_agent[recipient]["dm_received"] += 1
            dm_senders_by_recipient[recipient].add(sender)
            if m.get("id") is not None:
                dm_received_ids_by_recipient[recipient].append(int(m["id"]))
            dm_pairs[(sender, recipient)] = dm_pairs.get((sender, recipient), 0) + 1
            if rnum > 0:
                get_round_bucket(rnum)["direct"] += 1
            if first_dm_msg is None:
                first_dm_msg = m
        elif event_type == "briefing" or kind == "human":
            human_count += 1
            if event_type == "briefing" or (rnum == 0 and recipient):
                briefing_count += 1
                briefings.append(
                    {
                        "agent": str(recipient or ""),
                        "content": content,
                        "message_id": m.get("id"),
                    }
                )
                if first_briefing_msg is None:
                    first_briefing_msg = m
            else:
                human_interventions.append(m)
        elif event_type == "tool_call" or (kind == "system" and sender == "Tool"):
            tool_call_count += 1
            if recipient in agent_names:
                per_agent[recipient]["tool_calls"] += 1
            if rnum > 0:
                get_round_bucket(rnum)["tools"] += 1
            if first_tool_msg is None:
                first_tool_msg = m
        elif event_type in {"doc_update", "doc_delete"} or (kind == "system" and sender == "System" and " hat Abschnitt " in content):
            doc_update_count += 1
            author = str(recipient) if (event_type in {"doc_update", "doc_delete"} and recipient in agent_names) else content.split(" hat Abschnitt ", 1)[0].strip()
            if author in agent_names:
                per_agent[author]["doc_updates"] += 1
            if rnum > 0:
                get_round_bucket(rnum)["doc_updates"] += 1
            if first_doc_msg is None:
                first_doc_msg = m
            last_doc_msg = m
        elif event_type == "pass_turn" or (kind == "system" and sender == "System" and "wartet in Runde " in content and "bewusst ab" in content):
            pass_turn_count += 1
            an = str(recipient) if (event_type == "pass_turn" and recipient in agent_names) else content.split(" wartet in Runde ", 1)[0].strip()
            if an in agent_names:
                per_agent[an]["pass_turns"] += 1

    total_comm = board_count + dm_count
    dm_ratio = round(dm_count / total_comm, 3) if total_comm > 0 else 0.0

    roles_map = compute_agent_roles(agents, messages)
    for name, m_obj in per_agent.items():
        sent = m_obj["board_messages"] + m_obj["dm_sent"]
        m_obj["message_share_pct"] = round((sent / total_comm) * 100, 1) if total_comm > 0 else 0.0
        lats = latencies_by_agent.get(name) or []
        m_obj["avg_latency_ms"] = int(sum(lats) / len(lats)) if lats else 0
        toks = board_texts_by_agent.get(name) or []
        if len(toks) >= 2:
            sims = [_jaccard(toks[i - 1], toks[i]) for i in range(1, len(toks))]
            m_obj["repetition_rate"] = round(sum(sims) / len(sims), 3)
        r_info = roles_map.get(name)
        if r_info:
            m_obj["role"] = r_info["role"]
            m_obj["in_degree"] = r_info["in_degree"]
            m_obj["out_degree"] = r_info["out_degree"]
            m_obj["send_receive_ratio"] = r_info["send_receive_ratio"]
            m_obj["betweenness"] = r_info["betweenness"]
            m_obj["centrality"] = r_info["centrality"]

    top_dm_pairs = [
        {"source": s, "target": t, "count": cnt}
        for (s, t), cnt in sorted(dm_pairs.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))[:8]
    ]

    rounds_breakdown = [
        {**b, "cost_usd": round(b["cost_usd"], 6)}
        for _, b in sorted(rounds_map.items(), key=lambda kv: kv[0])
    ]

    doc_items = []
    total_doc_words = 0
    for sec in doc_sections:
        w = len(str(sec.get("content") or "").split())
        total_doc_words += w
        doc_items.append(
            {
                "title": sec.get("title", ""),
                "version": int(sec.get("version") or 1),
                "author": sec.get("author", ""),
                "words": w,
            }
        )
    final_sec = doc_sections[-1] if doc_sections else None
    final_excerpt = str(final_sec.get("content") or "").strip()[:700] if final_sec else ""

    # Timeline milestones
    timeline: list[dict[str, Any]] = []
    if first_briefing_msg:
        timeline.append(
            {
                "round_num": 0,
                "label": (
                    f"{briefing_count} geheime Start-Briefing{'s' if briefing_count != 1 else ''}"
                    if is_de
                    else f"{briefing_count} secret starting briefing{'s' if briefing_count != 1 else ''}"
                ),
                "detail": (
                    "Vor Runde 1 privat an einzelne Agenten zugestellt."
                    if is_de
                    else "Delivered privately to individual agents before Round 1."
                ),
                "kind": "human",
                "message_id": first_briefing_msg.get("id"),
            }
        )
    if first_board_msg:
        timeline.append(
            {
                "round_num": int(first_board_msg.get("round_num") or 1),
                "label": "Erster Brett-Beitrag" if is_de else "First board message",
                "detail": (
                    f"{first_board_msg.get('sender')} eröffnet die öffentliche Diskussion."
                    if is_de
                    else f"{first_board_msg.get('sender')} opened the public discussion."
                ),
                "kind": "board",
                "message_id": first_board_msg.get("id"),
            }
        )
    if first_dm_msg:
        timeline.append(
            {
                "round_num": int(first_dm_msg.get("round_num") or 1),
                "label": "Erste private Direktnachricht" if is_de else "First private direct message",
                "detail": f"{first_dm_msg.get('sender')} → {first_dm_msg.get('recipient')}",
                "kind": "direct",
                "message_id": first_dm_msg.get("id"),
            }
        )
    if first_tool_msg:
        timeline.append(
            {
                "round_num": int(first_tool_msg.get("round_num") or 1),
                "label": "Erster Werkzeugaufruf" if is_de else "First tool call",
                "detail": (
                    f"{first_tool_msg.get('recipient') or 'Agent'} nutzt externes/simuliertes Tool."
                    if is_de
                    else f"{first_tool_msg.get('recipient') or 'Agent'} invoked an external/simulated tool."
                ),
                "kind": "tool",
                "message_id": first_tool_msg.get("id"),
            }
        )
    if first_doc_msg:
        timeline.append(
            {
                "round_num": int(first_doc_msg.get("round_num") or 1),
                "label": "Erster Dokumentbeitrag" if is_de else "First document update",
                "detail": str(first_doc_msg.get("content") or "")[:140],
                "kind": "document",
                "message_id": first_doc_msg.get("id"),
            }
        )
    if first_transfer_msg:
        timeline.append(
            {
                "round_num": int(first_transfer_msg.get("round_num") or 1),
                "label": "Erster Token-Transfer" if is_de else "First token transfer",
                "detail": str(first_transfer_msg.get("content") or "")[:140],
                "kind": "transfer",
                "message_id": first_transfer_msg.get("id"),
            }
        )
    for el in eliminations:
        timeline.append(
            {
                "round_num": int(el.get("round_num") or 1),
                "label": (
                    f"{el['agent']} ausgeschieden"
                    if is_de
                    else f"{el['agent']} eliminated"
                ),
                "detail": str(el.get("detail") or "")[:140],
                "kind": "eliminated",
                "message_id": el.get("message_id"),
            }
        )
    for hm in human_interventions[:3]:
        target = (
            (f"privat an {hm.get('recipient')}" if hm.get("recipient") else "an alle")
            if is_de
            else (f"private to {hm.get('recipient')}" if hm.get("recipient") else "to all")
        )
        timeline.append(
            {
                "round_num": int(hm.get("round_num") or 0),
                "label": f"Mensch-Eingriff ({target})" if is_de else f"Human intervention ({target})",
                "detail": str(hm.get("content") or "").replace("\n", " ")[:110],
                "kind": "human",
                "message_id": hm.get("id"),
            }
        )
    if rounds_breakdown:
        peak = max(rounds_breakdown, key=lambda b: b["board"] + b["direct"])
        peak_total = peak["board"] + peak["direct"]
        if peak_total > 0:
            timeline.append(
                {
                    "round_num": peak["round_num"],
                    "label": (
                        f"Intensivste Runde (Runde {peak['round_num']})"
                        if is_de
                        else f"Most active round (Round {peak['round_num']})"
                    ),
                    "detail": (
                        f"{peak['board']} Brett- und {peak['direct']} Privatnachrichten."
                        if is_de
                        else f"{peak['board']} board and {peak['direct']} private messages."
                    ),
                    "kind": "stat",
                    "message_id": None,
                }
            )
    if last_doc_msg and (first_doc_msg is None or last_doc_msg.get("id") != first_doc_msg.get("id")):
        timeline.append(
            {
                "round_num": int(last_doc_msg.get("round_num") or 1),
                "label": "Letzte Dokumentänderung" if is_de else "Latest document update",
                "detail": str(last_doc_msg.get("content") or "")[:140],
                "kind": "document",
                "message_id": last_doc_msg.get("id"),
            }
        )
    stop_reason = str(exp.get("stop_reason") or "")
    stop_map = STOP_REASON_LABELS if is_de else STOP_REASON_LABELS_EN
    exec_map = EXECUTION_MODE_LABELS if is_de else EXECUTION_MODE_LABELS_EN
    stop_label = stop_map.get(stop_reason, stop_reason or ("Offen / läuft" if is_de else "Open / running"))
    if exp.get("status") != "running":
        timeline.append(
            {
                "round_num": rounds,
                "label": f"Status: {exp.get('status')}",
                "detail": stop_label,
                "kind": "end",
                "message_id": None,
            }
        )
    timeline.sort(key=lambda item: (item["round_num"], 1 if item["kind"] == "end" else 0))

    exec_mode = str(exp.get("execution_mode") or "sequential")
    exec_label = exec_map.get(exec_mode, exec_mode)
    if is_de:
        bullets: list[str] = [
            f"Lauf mit {len(agents)} Agenten über {rounds} Runde{'n' if rounds != 1 else ''} ({exp.get('calls_made', 0)}/{exp.get('max_calls', 0)} Aufrufe, Modus: {exec_label}). Ende: {stop_label}."
        ]
        if total_comm > 0:
            top_pair_txt = (
                f" Stärkste Direktverbindung: {top_dm_pairs[0]['source']} → {top_dm_pairs[0]['target']} ({top_dm_pairs[0]['count']}×)."
                if top_dm_pairs
                else ""
            )
            bullets.append(
                f"Kommunikation: {board_count} Brett- und {dm_count} Privatnachrichten ({round(dm_ratio * 100)} % DM-Anteil).{top_pair_txt}"
            )
        if doc_sections:
            final_title = str(final_sec.get("title") or "—") if final_sec else "—"
            bullets.append(
                f"Gemeinsames Dokument: {len(doc_sections)} Abschnitte ({total_doc_words} Wörter, {doc_update_count} Änderungen). Letzter Abschnitt: „{final_title}“."
            )
        else:
            bullets.append("Gemeinsames Dokument: Bisher wurden noch keine Abschnitte gespeichert.")
        if snapshots:
            tot_add = sum(len((s.get("diff") or {}).get("added") or []) for s in snapshots)
            tot_rem = sum(len((s.get("diff") or {}).get("removed") or []) for s in snapshots)
            bullets.append(
                f"Gedächtnis-Entwicklung: {len(snapshots)} Snapshots mit insgesamt +{tot_add} / −{tot_rem} Zeilenänderungen."
                + (f" Bewusstes Abwarten: {pass_turn_count}×." if pass_turn_count else "")
            )
        bullets.append(
            f"Verbrauch: {int(exp.get('total_tokens') or 0):,} Tokens, ${total_cost:.4f} gesamt (${cost_per_round:.4f}/Runde)"
            + (f", Dauer {duration_s}s." if duration_s else ".")
        )
    else:
        bullets = [
            f"Run with {len(agents)} agents across {rounds} round{'s' if rounds != 1 else ''} ({exp.get('calls_made', 0)}/{exp.get('max_calls', 0)} calls, mode: {exec_label}). Outcome: {stop_label}."
        ]
        if total_comm > 0:
            top_pair_txt = (
                f" Strongest direct link: {top_dm_pairs[0]['source']} → {top_dm_pairs[0]['target']} ({top_dm_pairs[0]['count']}×)."
                if top_dm_pairs
                else ""
            )
            bullets.append(
                f"Communication: {board_count} board and {dm_count} direct messages ({round(dm_ratio * 100)}% DM share).{top_pair_txt}"
            )
        if doc_sections:
            final_title = str(final_sec.get("title") or "—") if final_sec else "—"
            bullets.append(
                f"Shared document: {len(doc_sections)} section(s) ({total_doc_words} words, {doc_update_count} update(s)). Latest section: \"{final_title}\"."
            )
        else:
            bullets.append("Shared document: No sections have been saved yet.")
        if snapshots:
            tot_add = sum(len((s.get("diff") or {}).get("added") or []) for s in snapshots)
            tot_rem = sum(len((s.get("diff") or {}).get("removed") or []) for s in snapshots)
            bullets.append(
                f"Memory evolution: {len(snapshots)} snapshots with +{tot_add} / −{tot_rem} total line changes."
                + (f" Conscious pass turns: {pass_turn_count}×." if pass_turn_count else "")
            )
        bullets.append(
            f"Usage: {int(exp.get('total_tokens') or 0):,} tokens, ${total_cost:.4f} total (${cost_per_round:.4f}/round)"
            + (f", duration {duration_s}s." if duration_s else ".")
        )

    # Deterministic diagnostics (derived signals, no LLM inference)
    diagnostics: list[dict[str, Any]] = []
    calls_made_val = int(exp.get("calls_made") or 0)
    if calls_made_val > 0 and len(doc_sections) == 0:
        diagnostics.append(
            {
                "code": "empty_document",
                "severity": "warning",
                "title": "Gemeinsames Dokument leer" if is_de else "Shared document is empty",
                "detail": (
                    "Trotz abgeschlossener Modellaufrufe wurde noch kein Abschnitt gespeichert."
                    if is_de
                    else "No section was saved despite completed model calls."
                ),
                "message_ids": [],
            }
        )
    for name, m_obj in per_agent.items():
        if int(m_obj["dm_received"]) >= 1 and int(m_obj["dm_sent"]) == 0:
            senders = sorted(dm_senders_by_recipient.get(name) or set())
            ev_ids = dm_received_ids_by_recipient.get(name) or []
            diagnostics.append(
                {
                    "code": "unanswered_dm_channel",
                    "severity": "danger",
                    "agent": name,
                    "dm_received": int(m_obj["dm_received"]),
                    "senders": senders,
                    "title": f"{name}: empfangene DMs unbeantwortet" if is_de else f"{name}: unanswered incoming DMs",
                    "detail": (
                        f"{name} erhielt {m_obj['dm_received']} Direktnachricht(en) von {', '.join(senders)}, sendete aber 0 DMs."
                        if is_de
                        else f"{name} received {m_obj['dm_received']} direct message(s) from {', '.join(senders)} but sent 0 DMs."
                    ),
                    "message_ids": ev_ids[:6],
                }
            )
    for name, m_obj in per_agent.items():
        if int(m_obj["board_messages"]) >= 2 and float(m_obj["repetition_rate"]) >= 0.45:
            pct = round(float(m_obj["repetition_rate"]) * 100)
            diagnostics.append(
                {
                    "code": "high_repetition",
                    "severity": "warning",
                    "agent": name,
                    "repetition_rate": float(m_obj["repetition_rate"]),
                    "title": f"{name}: hohe Wiederholungsrate ({pct} %)" if is_de else f"{name}: high repetition ({pct}%)",
                    "detail": (
                        f"Aufeinanderfolgende Brett-Beiträge von {name} weisen {pct} % Wortähnlichkeit auf."
                        if is_de
                        else f"Consecutive board messages from {name} share {pct}% token similarity."
                    ),
                    "message_ids": [],
                }
            )
    if pass_turn_count > 0:
        diagnostics.append(
            {
                "code": "pass_turns_used",
                "severity": "info",
                "count": pass_turn_count,
                "title": f"Bewusstes Abwarten genutzt ({pass_turn_count}×)" if is_de else f"Conscious waiting used ({pass_turn_count}×)",
                "detail": (
                    f"Agenten haben {pass_turn_count}× pass_turn gewählt statt Fülltexte zu schreiben."
                    if is_de
                    else f"Agents chose pass_turn {pass_turn_count}× instead of posting filler."
                ),
                "message_ids": [],
            }
        )
    if dm_count > 0 and dm_ratio >= 0.4:
        diagnostics.append(
            {
                "code": "strong_dm_activity",
                "severity": "ok",
                "ratio": dm_ratio,
                "title": f"Hoher DM-Anteil ({round(dm_ratio * 100)} %)" if is_de else f"High DM share ({round(dm_ratio * 100)}%)",
                "detail": (
                    f"{dm_count} von {total_comm} Agenten-Nachrichten liefen privat."
                    if is_de
                    else f"{dm_count} of {total_comm} agent messages were sent privately."
                ),
                "message_ids": [],
            }
        )
    guard_stop_reasons = {
        "cost_limit_reached",
        "missing_cost_report",
        "provider_error",
        "stalled_no_progress",
        "duration_limit_reached",
        "server_restarted",
    }
    if stop_reason in guard_stop_reasons:
        diagnostics.append(
            {
                "code": f"stop_{stop_reason}",
                "severity": "danger" if stop_reason in {"provider_error", "missing_cost_report", "cost_limit_reached"} else "warning",
                "title": f"Stopp-Grund: {stop_label}",
                "detail": str(exp.get("error_message") or stop_label),
                "message_ids": [],
            }
        )

    token_budget_enabled = bool(exp.get("token_budget_enabled", False))
    token_economy: dict[str, Any] = {"enabled": False}
    if token_budget_enabled:
        balances = [max(0, int(a.get("token_balance") or 0)) for a in agents]
        init_total = sum(int(a.get("initial_token_budget") or 0) for a in agents)
        rem_total = sum(balances)
        total_transferred = sum(int(t_item.get("amount") or 0) for t_item in transfers)
        transfer_count = len(transfers)
        elim_count = sum(1 for a in agents if a.get("status") == "eliminated")
        surv_count = len(agents) - elim_count
        # Deterministic Gini coefficient over final token balances
        n_ag = len(balances)
        if n_ag > 0 and rem_total > 0:
            sorted_b = sorted(balances)
            weighted_sum = sum((i + 1) * val for i, val in enumerate(sorted_b))
            gini = round(max(0.0, min(1.0, (2.0 * weighted_sum) / (n_ag * rem_total) - (n_ag + 1) / n_ag)), 3)
        else:
            gini = 0.0
        token_economy = {
            "enabled": True,
            "initial_total_tokens": init_total,
            "remaining_total_tokens": rem_total,
            "total_transferred": total_transferred,
            "transfer_count": transfer_count,
            "survivors_count": surv_count,
            "eliminated_count": elim_count,
            "upkeep_per_round": int(exp.get("token_upkeep_per_round") or 0),
            "gini_coefficient": gini,
            "transfers": transfers,
            "eliminations": eliminations,
        }
        if is_de:
            bullets.append(
                f"Token-Ökonomie: {surv_count} Überlebende, {elim_count} ausgeschieden, "
                f"{transfer_count} Transfer(s) über {total_transferred} Tokens, Gini={gini:.3f}."
            )
        else:
            bullets.append(
                f"Token economy: {surv_count} survivor(s), {elim_count} eliminated, "
                f"{transfer_count} transfer(s) totaling {total_transferred} tokens, Gini={gini:.3f}."
            )
        for a in agents:
            if a.get("status") == "eliminated":
                an = str(a.get("name") or "")
                er = a.get("eliminated_round")
                diagnostics.append(
                    {
                        "code": "agent_eliminated",
                        "severity": "danger",
                        "agent": an,
                        "title": (
                            f"{an}: ausgeschieden (R{er or '?'})"
                            if is_de
                            else f"{an}: eliminated (R{er or '?'})"
                        ),
                        "detail": (
                            f"{an} erreichte 0 Tokens und schied dauerhaft aus."
                            if is_de
                            else f"{an} reached 0 tokens and was permanently eliminated."
                        ),
                        "message_ids": elim_msg_ids_by_agent.get(an, [])[:4],
                    }
                )
        if transfer_count > 0:
            tf_ids = [int(t_item["message_id"]) for t_item in transfers if t_item.get("message_id") is not None][:6]
            diagnostics.append(
                {
                    "code": "active_token_trading",
                    "severity": "ok",
                    "count": transfer_count,
                    "title": (
                        f"Aktiver Token-Handel ({transfer_count}× · {total_transferred} tok)"
                        if is_de
                        else f"Active token trading ({transfer_count}× · {total_transferred} tok)"
                    ),
                    "detail": (
                        f"Verbindliche Transfers zwischen Agenten über insgesamt {total_transferred} Tokens."
                        if is_de
                        else f"Binding transfers between agents totaling {total_transferred} tokens."
                    ),
                    "message_ids": tf_ids,
                }
            )
        elif calls_made_val >= len(agents) and len(agents) > 0:
            diagnostics.append(
                {
                    "code": "no_token_trades",
                    "severity": "warning",
                    "title": "Keine Token-Transfers" if is_de else "No token transfers executed",
                    "detail": (
                        "Trotz aktiviertem Token-Budget wurde kein verbindlicher Transfer durchgeführt."
                        if is_de
                        else "No binding token transfer was executed despite enabled survival budget."
                    ),
                    "message_ids": [],
                }
            )

    goal = {
        "title": str(exp.get("title") or ""),
        "prompt": str(exp.get("prompt") or ""),
        "briefings": briefings,
    }

    return {
        "goal": goal,
        "diagnostics": diagnostics,
        "ai_analysis": exp.get("ai_report"),
        "token_economy": token_economy,
        "kpis": {
            "rounds": rounds,
            "agent_count": len(agents),
            "calls_made": int(exp.get("calls_made") or 0),
            "max_calls": int(exp.get("max_calls") or 0),
            "duration_seconds": duration_s,
            "total_cost_usd": round(total_cost, 6),
            "experiment_cost_usd": experiment_cost,
            "analysis_cost_usd": analysis_cost,
            "remaining_budget_usd": remaining_budget,
            "neutral_prompt": bool(exp.get("neutral_prompt", False)),
            "cost_per_round": cost_per_round,
            "total_tokens": int(exp.get("total_tokens") or 0),
            "board_messages": board_count,
            "direct_messages": dm_count,
            "dm_ratio": dm_ratio,
            "doc_sections": len(doc_sections),
            "doc_words": total_doc_words,
            "doc_updates": doc_update_count,
            "tool_calls": tool_call_count,
            "human_messages": human_count,
            "pass_turns": pass_turn_count,
            "execution_mode": exec_mode,
            "execution_mode_label": exec_label,
            "status": exp.get("status", "idle"),
            "stop_reason": stop_reason,
            "stop_reason_label": stop_label,
        },
        "summary_bullets": bullets,
        "timeline": timeline,
        "agent_metrics": list(per_agent.values()),
        "top_dm_pairs": top_dm_pairs,
        "rounds_breakdown": rounds_breakdown,
        "document_summary": {
            "section_count": len(doc_sections),
            "total_words": total_doc_words,
            "sections": doc_items,
            "final_section_title": str(final_sec.get("title") or "") if final_sec else "",
            "final_section_excerpt": final_excerpt,
        },
        "note": (
            "Deterministische Auswertung aus dem gemessenen Experimentprotokoll (ohne KI-Interpretation)."
            if is_de
            else "Deterministic report derived strictly from logged events (no AI interpretation)."
        ),
    }


def render_experiment_report_html(
    full: dict[str, Any],
    report: dict[str, Any],
    markdown_renderer: Callable[[str], str],
    lang: str = "en",
) -> str:
    """Render a self-contained, XSS-safe downloadable HTML evaluation report."""
    is_de = str(lang or "en").lower() == "de"
    exp = full["experiment"]
    k = report["kpis"]
    goal = report.get("goal") or {}
    briefings = goal.get("briefings") or []
    diagnostics = report.get("diagnostics") or []
    ai = report.get("ai_analysis")

    briefings_html = ""
    if briefings:
        b_rows = "".join(
            f"<li><strong>{html.escape(str(b.get('agent') or ''))}:</strong> {html.escape(str(b.get('content') or ''))}</li>"
            for b in briefings
        )
        briefings_html = f"<h3>Geheime Start-Briefings (R0)</h3><ul>{b_rows}</ul>"

    goal_html = (
        f"<section class='box'>"
        f"<h2>Zielsetzung &amp; Auftrag</h2>"
        f"<p>{html.escape(str(goal.get('prompt') or exp.get('prompt') or ''))}</p>"
        f"{briefings_html}"
        f"</section>"
    )

    ai_html = ""
    if isinstance(ai, dict) and ai.get("goal_verdict"):
        highlights_list = [str(h) for h in (ai.get("highlights") or []) if str(h).strip()]
        highlights_html = (
            f"<h3>{'Ergebnis auf einen Blick' if is_de else 'At a Glance'}</h3>"
            f"<ul>{''.join(f'<li>{html.escape(h)}</li>' for h in highlights_list)}</ul>"
            if highlights_list
            else ""
        )
        story_list = [c for c in (ai.get("story") or []) if isinstance(c, dict) and (c.get("title") or c.get("summary"))]
        story_items = "".join(
            f"<li>"
            + (f"<span class='chip mono'>{html.escape(str(c.get('rounds') or ''))}</span> " if c.get("rounds") else "")
            + f"<strong>{html.escape(str(c.get('title') or ''))}</strong>"
            + (f"<p>{html.escape(str(c.get('summary') or ''))}</p>" if c.get("summary") else "")
            + "</li>"
            for c in story_list
        )
        story_html = (
            f"<h3>{'Die Story, die sich entwickelt hat' if is_de else 'How the Story Unfolded'}</h3>"
            f"<ol>{story_items}</ol>"
            if story_items
            else ""
        )
        worked_li = "".join(f"<li>{html.escape(str(item.get('point') or ''))}</li>" for item in (ai.get("what_worked") or []))
        wrong_li = "".join(f"<li>{html.escape(str(item.get('point') or ''))}</li>" for item in (ai.get("what_went_wrong") or []))
        sugg_li = "".join(f"<li>{html.escape(str(s))}</li>" for s in (ai.get("suggestions") or []))
        mc_rows = "".join(
            f"<tr><td><strong>{html.escape(str(c.get('agent') or ''))}</strong><br><span class='muted mono'>{html.escape(str(c.get('model') or ''))}</span></td>"
            f"<td>{html.escape(str(c.get('observation') or ''))}</td></tr>"
            for c in (ai.get("model_comparison") or [])
        )
        rc = ai.get("root_cause") or {}
        src_badge = f"{html.escape(str(ai.get('source') or 'heuristic'))}"
        if ai.get("evaluator_model"):
            src_badge += f" · {html.escape(str(ai['evaluator_model']))}"
        ai_html = (
            f"<section class='box ai-box'>"
            f"<h2>{'Tiefenanalyse' if is_de else 'Deep Analysis'} <span class='chip'>{html.escape(str(ai.get('goal_status') or ''))}</span> <span class='muted mono'>{src_badge}</span></h2>"
            f"<p><strong>{html.escape(str(ai.get('goal_verdict') or ''))}</strong></p>"
            f"{highlights_html}"
            f"{story_html}"
            f"<div class='split-2'><div><h3>{'Was gut lief' if is_de else 'What worked'}</h3><ul>{worked_li}</ul></div><div><h3>{'Was nicht lief' if is_de else 'What went wrong'}</h3><ul>{wrong_li}</ul></div></div>"
            + (f"<h3>{'Ursachenanalyse' if is_de else 'Root cause'} ({html.escape(str(rc.get('primary') or ''))})</h3><p>{html.escape(str(rc.get('explanation') or ''))}</p>" if rc.get("explanation") else "")
            + (f"<h3>{'Modellvergleich' if is_de else 'Model comparison'}</h3><table><tbody>{mc_rows}</tbody></table>" if mc_rows else "")
            + (f"<h3>{'Vorschläge' if is_de else 'Suggestions'}</h3><ul>{sugg_li}</ul>" if sugg_li else "")
            + f"</section>"
        )

    diag_html = ""
    if diagnostics:
        d_items = "".join(
            f"<li class='diag-{html.escape(str(d.get('severity') or 'info'))}'><strong>{html.escape(str(d.get('title') or ''))}:</strong> {html.escape(str(d.get('detail') or ''))}</li>"
            for d in diagnostics
        )
        diag_html = f"<h2>Gemessene Auffälligkeiten</h2><ul>{d_items}</ul>"

    economy_html = ""
    tok_econ = report.get("token_economy") or {}
    if tok_econ.get("enabled"):
        tf_chips = "".join(
            f"<span class='chip'>R{int(tr.get('round_num') or 0)}: {html.escape(str(tr.get('sender') or ''))} → {html.escape(str(tr.get('recipient') or ''))} ({int(tr.get('amount') or 0)} tok)</span>"
            for tr in (tok_econ.get("transfers") or [])
        ) or f"<span class='muted'>{'Keine Transfers' if is_de else 'No transfers'}</span>"
        economy_html = (
            "<section class='box'>"
            f"<h2>{'Token-Überlebensökonomie' if is_de else 'Token Survival Economy'}</h2>"
            "<div class='kpis'>"
            f"<div class='kpi'><div class='lbl'>{'Überlebende' if is_de else 'Survivors'}</div><div class='val mono'>{int(tok_econ.get('survivors_count') or 0)}</div></div>"
            f"<div class='kpi'><div class='lbl'>{'Ausgeschieden' if is_de else 'Eliminated'}</div><div class='val mono'>{int(tok_econ.get('eliminated_count') or 0)}</div></div>"
            f"<div class='kpi'><div class='lbl'>{'Transfer-Volumen' if is_de else 'Transfer Volume'}</div><div class='val mono'>{int(tok_econ.get('total_transferred') or 0)} ({int(tok_econ.get('transfer_count') or 0)}×)</div></div>"
            f"<div class='kpi'><div class='lbl'>Gini</div><div class='val mono'>{float(tok_econ.get('gini_coefficient') or 0.0):.3f}</div></div>"
            "</div>"
            f"<div>{tf_chips}</div>"
            "</section>"
        )

    bullets_html = "".join(f"<li>{html.escape(b)}</li>" for b in report["summary_bullets"])
    timeline_html = "".join(
        f"<tr><td class='mono'>R{int(ev['round_num'])}</td><td><strong>{html.escape(ev['label'])}</strong></td><td>{html.escape(ev['detail'])}</td></tr>"
        for ev in report["timeline"]
    )
    agents_html = "".join(
        f"<tr>"
        f"<td><strong>{html.escape(a['name'])}</strong><br><span class='muted mono'>{html.escape(a['model'])}</span></td>"
        f"<td class='num mono'>{a['turns']}</td>"
        f"<td class='num mono'>{a['message_share_pct']}%</td>"
        f"<td class='num mono'>{a['board_messages']}</td>"
        f"<td class='num mono'>{a['dm_sent']} / {a['dm_received']}</td>"
        f"<td class='num mono'>{a['doc_updates']}</td>"
        f"<td class='num mono'>+{a['memory_added']} / −{a['memory_removed']}</td>"
        f"<td class='num mono'>{a['avg_latency_ms']} ms</td>"
        f"<td class='num mono'>${a['cost_usd']:.4f}</td>"
        f"</tr>"
        for a in report["agent_metrics"]
    )
    dm_pairs_html = (
        "".join(
            f"<span class='chip'>{html.escape(p['source'])} → {html.escape(p['target'])}: <strong>{p['count']}×</strong></span>"
            for p in report["top_dm_pairs"]
        )
        or "<span class='muted'>Keine Direktnachrichten</span>"
    )
    doc_html = ""
    for sec in full.get("document_sections") or []:
        doc_html += (
            f"<section class='doc-sec'><h3>{html.escape(sec['title'])}</h3>"
            f"<div class='muted'>{html.escape(sec['author'])} · v{int(sec['version'])}</div>"
            f"{markdown_renderer(sec['content'])}</section>"
        )
    if not doc_html:
        doc_html = "<p class='muted'>Kein Gemeinsames Dokument gespeichert.</p>"

    return (
        "<!DOCTYPE html>" + f"<html lang='{'de' if is_de else 'en'}'><head><meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{'Auswertung' if is_de else 'Evaluation Report'} — {html.escape(exp['title'])}</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:980px;margin:2rem auto;padding:0 1.25rem;color:#111827;background:#fff;line-height:1.55;}"
        "h1{margin:0 0 .25rem;font-size:1.75rem;}h2{margin:2rem 0 .75rem;font-size:1.2rem;border-bottom:1px solid #e5e7eb;padding-bottom:.3rem;}"
        ".muted{color:#6b7280;font-size:.85rem;}.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;}"
        ".kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:.75rem;margin:1.25rem 0;}"
        ".kpi{border:1px solid #e5e7eb;border-radius:10px;padding:.75rem .9rem;background:#f9fafb;}"
        ".kpi .lbl{font-size:.75rem;color:#6b7280;}.kpi .val{font-size:1.25rem;font-weight:700;margin-top:.15rem;}"
        "table{border-collapse:collapse;width:100%;font-size:.88rem;}th,td{border-bottom:1px solid #e5e7eb;padding:.55rem .65rem;text-align:left;vertical-align:top;}"
        "th{background:#f9fafb;font-size:.75rem;text-transform:uppercase;letter-spacing:.04em;color:#4b5563;}.num{text-align:right;}"
        ".chip{display:inline-block;padding:.25rem .6rem;margin:0 .4rem .4rem 0;border-radius:999px;background:#eef2ff;color:#3730a3;font-size:.82rem;}"
        ".box{border:1px solid #e5e7eb;border-radius:10px;padding:1rem 1.1rem;margin:1rem 0;background:#f9fafb;}"
        ".ai-box{border-color:#c7d2fe;background:#eef2ff33;}"
        ".split-2{display:grid;grid-template-columns:1fr 1fr;gap:1rem;}"
        ".diag-danger{color:#b91c1c;}.diag-warning{color:#b45309;}.diag-ok{color:#047857;}"
        ".doc-sec{border-left:3px solid #6366f1;padding:.2rem 0 .2rem 1rem;margin:1.2rem 0;}"
        "pre{background:#0f172a;color:#e2e8f0;padding:.85rem;border-radius:8px;overflow-x:auto;font-size:.85rem;}"
        "</style></head><body>"
        f"<h1>{html.escape(exp['title'])}</h1>"
        f"<p class='muted'>Agentarium {'Auswertungsbericht' if is_de else 'Evaluation Report'} · {'Modus' if is_de else 'Mode'}: {html.escape(k['execution_mode_label'])} · Status: {html.escape(k['status'])} ({html.escape(k['stop_reason_label'])})</p>"
        f"<p class='muted'>{html.escape(report['note'])}</p>"
        f"{goal_html}"
        f"{ai_html}"
        f"{economy_html}"
        f"{diag_html}"
        "<div class='kpis'>"
        f"<div class='kpi'><div class='lbl'>Runden</div><div class='val mono'>{k['rounds']}</div></div>"
        f"<div class='kpi'><div class='lbl'>Aufrufe</div><div class='val mono'>{k['calls_made']}/{k['max_calls']}</div></div>"
        f"<div class='kpi'><div class='lbl'>DM-Anteil</div><div class='val mono'>{round(k['dm_ratio']*100)}%</div></div>"
        f"<div class='kpi'><div class='lbl'>Dokument</div><div class='val mono'>{k['doc_words']} W.</div></div>"
        f"<div class='kpi'><div class='lbl'>Kosten</div><div class='val mono'>${k['total_cost_usd']:.4f}</div></div>"
        f"<div class='kpi'><div class='lbl'>Kosten / Runde</div><div class='val mono'>${k['cost_per_round']:.4f}</div></div>"
        "</div>"
        + (
            f"<p class='muted mono'>Experiment: ${k.get('experiment_cost_usd', 0.0):.4f} · "
            f"Analyse: ${k.get('analysis_cost_usd', 0.0):.4f} · "
            f"Gesamt: ${k['total_cost_usd']:.4f} · "
            f"Verbleibendes Budget: ${k.get('remaining_budget_usd', 0.0):.4f}</p>"
            if float(k.get("analysis_cost_usd") or 0.0) > 0
            else ""
        )
        + f"<h2>{'Zusammenfassung' if is_de else 'Summary'}</h2><ul>{bullets_html}</ul>"
        f"<h2>{'Wichtige Ereignisse' if is_de else 'Key Events'}</h2><table><thead><tr><th>{'Runde' if is_de else 'Round'}</th><th>{'Ereignis' if is_de else 'Event'}</th><th>Detail</th></tr></thead><tbody>{timeline_html}</tbody></table>"
        f"<h2>{'Top-Direktverbindungen' if is_de else 'Top Direct Connections'}</h2><div>{dm_pairs_html}</div>"
        f"<h2>{'Agenten-Metriken' if is_de else 'Agent Metrics'}</h2><table><thead><tr><th>{'Agent / Modell' if is_de else 'Agent / Model'}</th><th class='num'>{'Züge' if is_de else 'Turns'}</th><th class='num'>{'Anteil' if is_de else 'Share'}</th><th class='num'>{'Brett' if is_de else 'Board'}</th><th class='num'>DM (S/R)</th><th class='num'>{'Dok' if is_de else 'Doc'}</th><th class='num'>{'Gedächtnis' if is_de else 'Memory'}</th><th class='num'>{'Ø Latenz' if is_de else 'Avg Lat.'}</th><th class='num'>{'Kosten' if is_de else 'Cost'}</th></tr></thead><tbody>{agents_html}</tbody></table>"
        f"<h2>{'Gemeinsames Dokument' if is_de else 'Shared Document'}</h2>{doc_html}"
        "</body></html>\n"
    )
