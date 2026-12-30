from __future__ import annotations

from typing import Any, Optional

from app.config import Settings
from app.db import utc_now_iso
from app.orchestration.parser import _extract_json_dict
from app.providers.base import ProviderError
from app.providers.openrouter import OpenRouterProvider

VALID_GOAL_STATUS = {"achieved", "partial", "not_achieved", "open_ended"}
VALID_ROOT_CAUSES = {"model", "prompt", "mode", "mixed", "none"}


def _clean_evidence_ids(raw: Any, valid_ids: set[int]) -> list[int]:
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    seen: set[int] = set()
    for item in raw:
        try:
            mid = int(item)
        except (TypeError, ValueError):
            continue
        if mid in valid_ids and mid not in seen:
            seen.add(mid)
            out.append(mid)
        if len(out) >= 6:
            break
    return out


def _clean_point_list(raw: Any, valid_ids: set[int], max_items: int = 6) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw[:max_items]:
        if isinstance(item, str) and item.strip():
            out.append({"point": item.strip()[:400], "evidence_ids": []})
        elif isinstance(item, dict):
            txt = str(item.get("point") or item.get("text") or "").strip()[:400]
            if txt:
                out.append(
                    {
                        "point": txt,
                        "evidence_ids": _clean_evidence_ids(item.get("evidence_ids"), valid_ids),
                    }
                )
    return out


def _clean_highlights(raw: Any, max_items: int = 5) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        txt = str(item or "").strip()
        if txt:
            out.append(txt[:240])
        if len(out) >= max_items:
            break
    return out


def _clean_story_list(raw: Any, valid_ids: set[int], max_items: int = 6) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        rounds = str(item.get("rounds") or "").strip()[:40]
        title = str(item.get("title") or "").strip()[:120]
        summary = str(item.get("summary") or item.get("text") or "").strip()[:650]
        if title or summary:
            out.append(
                {
                    "rounds": rounds,
                    "title": title,
                    "summary": summary,
                    "evidence_ids": _clean_evidence_ids(item.get("evidence_ids"), valid_ids),
                }
            )
        if len(out) >= max_items:
            break
    return out


def _build_per_agent_dm_receipt_summary(
    agents: list[dict[str, Any]],
    messages: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Map each agent name to the direct messages sent to them (with round & msg ID)."""
    agent_names = {a["name"] for a in agents}
    received: dict[str, list[dict[str, Any]]] = {a["name"]: [] for a in agents}
    for m in messages:
        if m.get("kind") == "direct" and m.get("recipient") in agent_names and m.get("sender") in agent_names:
            received[str(m["recipient"])].append(
                {
                    "id": int(m["id"]),
                    "round_num": int(m.get("round_num") or 0),
                    "sender": str(m.get("sender")),
                }
            )
    return received


def _short_model(model_id: str) -> str:
    raw = str(model_id or "").strip()
    return raw.split("/", 1)[1] if "/" in raw else (raw or "—")


def _build_heuristic_analysis(
    full: dict[str, Any],
    report: dict[str, Any],
    *,
    language: str = "en",
    fallback_reason: str = "",
) -> dict[str, Any]:
    """Zero-cost deterministic deep analysis derived from logs, diagnostics, and metrics."""
    lang = "de" if language == "de" else "en"
    exp = full["experiment"]
    agents = full.get("agents") or []
    messages = full.get("messages") or []
    doc_sections = full.get("document_sections") or []
    k = report.get("kpis") or {}
    diagnostics = report.get("diagnostics") or []
    agent_metrics = report.get("agent_metrics") or []
    dm_pairs = report.get("top_dm_pairs") or []
    goal = report.get("goal") or {}

    received_map = _build_per_agent_dm_receipt_summary(agents, messages)
    diag_by_code: dict[str, list[dict[str, Any]]] = {}
    for d in diagnostics:
        diag_by_code.setdefault(str(d.get("code") or ""), []).append(d)

    unanswered = diag_by_code.get("unanswered_dm_channel") or []
    empty_doc = bool(diag_by_code.get("empty_document"))
    high_rep = diag_by_code.get("high_repetition") or []
    stop_reason = str(k.get("stop_reason") or "")
    exec_mode = str(k.get("execution_mode") or "sequential")
    doc_count = len(doc_sections)
    dm_count = int(k.get("direct_messages") or 0)
    board_count = int(k.get("board_messages") or 0)
    pass_count = int(k.get("pass_turns") or 0)
    calls_made = int(k.get("calls_made") or 0)
    max_calls = int(k.get("max_calls") or 0)
    briefing_count = len(goal.get("briefings") or [])

    doc_msg_ids = [
        int(m["id"])
        for m in messages
        if str(m.get("event_type") or "") in {"doc_update", "doc_delete"}
        or (m.get("kind") == "system" and m.get("sender") == "System" and " hat Abschnitt " in str(m.get("content") or ""))
    ]
    dm_msg_ids = [int(m["id"]) for m in messages if m.get("kind") == "direct"]
    board_msg_ids = [int(m["id"]) for m in messages if m.get("kind") == "board"]

    # Goal status heuristic
    error_stop = stop_reason in {"provider_error", "missing_cost_report", "cost_limit_reached", "server_restarted"}
    if calls_made == 0:
        goal_status = "open_ended"
        goal_verdict = (
            "Noch keine Modellaufrufe ausgeführt."
            if lang == "de"
            else "No model turns have been executed yet."
        )
    elif error_stop and doc_count == 0:
        goal_status = "not_achieved"
        goal_verdict = (
            f"Der Lauf wurde vorzeitig gestoppt ({k.get('stop_reason_label') or stop_reason}), ohne dass ein Dokument-Ergebnis gespeichert wurde."
            if lang == "de"
            else f"The run stopped early ({stop_reason}) before any shared document result was saved."
        )
    elif empty_doc and unanswered:
        goal_status = "not_achieved"
        who = ", ".join(str(d.get("agent") or "") for d in unanswered if d.get("agent"))
        goal_verdict = (
            f"Die Kette bzw. das Ziel blieb unvollständig: Das Dokument ist leer und {who} hat empfangene Direktnachrichten nicht weitergeleitet."
            if lang == "de"
            else f"The goal was not completed: the shared document is empty and {who} received direct messages without replying/forwarding via DM."
        )
    elif empty_doc:
        if any(kw in str(goal.get("prompt") or "").lower() for kw in ("open-ended", "offenes", "eigenleben", "free life")):
            goal_status = "open_ended"
            goal_verdict = (
                "Offenes Experiment ohne festes Enddokument — bisher fand die Aktivität ausschließlich in der Kommunikation statt."
                if lang == "de"
                else "Open-ended experiment with no fixed deliverable — activity so far happened purely in communication."
            )
        else:
            goal_status = "partial"
            goal_verdict = (
                "Es gab Kommunikation, aber bisher wurde kein Ergebnis im Gemeinsamen Dokument gespeichert."
                if lang == "de"
                else "Agents communicated, but no final result has been saved to the shared document yet."
            )
    elif unanswered or error_stop or stop_reason == "duration_limit_reached":
        goal_status = "partial"
        goal_verdict = (
            f"Teilweise erreicht: {doc_count} Dokumentabschnitt(e) gespeichert, aber es gab Unterbrechungen oder einseitige DM-Kanäle."
            if lang == "de"
            else f"Partially achieved: {doc_count} document section(s) saved, though there were interruptions or one-way DM channels."
        )
    else:
        goal_status = "achieved"
        goal_verdict = (
            f"Dokument-Ergebnis liegt vor ({doc_count} Abschnitt(e), {k.get('doc_words', 0)} Wörter) bei {calls_made}/{max_calls} Aufrufen."
            if lang == "de"
            else f"Shared document output produced ({doc_count} section(s), {k.get('doc_words', 0)} words) in {calls_made}/{max_calls} calls."
        )

    what_worked: list[dict[str, Any]] = []
    what_went_wrong: list[dict[str, Any]] = []
    suggestions: list[str] = []

    if briefing_count > 0:
        what_worked.append(
            {
                "point": (
                    f"{briefing_count} geheime Start-Briefing(s) wurden vor Runde 1 privat zugestellt."
                    if lang == "de"
                    else f"{briefing_count} secret starting briefing(s) were delivered privately before Round 1."
                ),
                "evidence_ids": [int(b["message_id"]) for b in (goal.get("briefings") or []) if b.get("message_id")][:3],
            }
        )
    if doc_count > 0:
        what_worked.append(
            {
                "point": (
                    f"Die Gruppe speicherte {doc_count} Abschnitt(e) ({k.get('doc_words', 0)} Wörter) im Gemeinsamen Dokument."
                    if lang == "de"
                    else f"The team saved {doc_count} section(s) ({k.get('doc_words', 0)} words) into the shared document."
                ),
                "evidence_ids": doc_msg_ids[:3],
            }
        )
    if dm_count > 0:
        top_p = dm_pairs[0] if dm_pairs else None
        extra = (
            f" ({top_p['source']} → {top_p['target']}: {top_p['count']}×)"
            if top_p
            else ""
        )
        what_worked.append(
            {
                "point": (
                    f"Aktive Nutzung privater Direktnachrichten ({dm_count} DMs, {round(float(k.get('dm_ratio') or 0) * 100)} % Anteil){extra}."
                    if lang == "de"
                    else f"Active private coordination ({dm_count} DMs, {round(float(k.get('dm_ratio') or 0) * 100)}% share){extra}."
                ),
                "evidence_ids": dm_msg_ids[:3],
            }
        )
    elif board_count > 0:
        what_worked.append(
            {
                "point": (
                    f"Alle {board_count} Beiträge liefen geordnet über das öffentliche Brett."
                    if lang == "de"
                    else f"All {board_count} messages flowed cleanly through the public board."
                ),
                "evidence_ids": board_msg_ids[:3],
            }
        )
    if pass_count > 0:
        what_worked.append(
            {
                "point": (
                    f"Agenten nutzten bewusstes Abwarten ({pass_count}× pass_turn), statt leere Fülltexte zu erzeugen."
                    if lang == "de"
                    else f"Agents used conscious waiting ({pass_count}× pass_turn) instead of posting filler text."
                ),
                "evidence_ids": [],
            }
        )
    if not what_worked:
        what_worked.append(
            {
                "point": (
                    "Das Experiment lief technisch stabil durch."
                    if lang == "de"
                    else "The experiment executed cleanly without crashes."
                ),
                "evidence_ids": [],
            }
        )

    # What went wrong
    for d in unanswered:
        an = str(d.get("agent") or "")
        ev_ids = [int(x) for x in (d.get("message_ids") or [])][:4]
        senders = ", ".join(d.get("senders") or []) or "peers"
        cnt = int(d.get("dm_received") or len(ev_ids))
        what_went_wrong.append(
            {
                "point": (
                    f"{an} erhielt {cnt} Direktnachricht(en) von {senders}, sendete aber selbst 0 Direktnachrichten (möglicher Kontext-/Posteingangs-Blindspot)."
                    if lang == "de"
                    else f"{an} received {cnt} direct message(s) from {senders} but sent 0 DMs back (possible inbox/context blind spot)."
                ),
                "evidence_ids": ev_ids,
            }
        )
    if empty_doc and calls_made > 0:
        what_went_wrong.append(
            {
                "point": (
                    "Kein einziges document_update gespeichert — das Gemeinsame Dokument blieb leer."
                    if lang == "de"
                    else "Zero document_updates were saved — the shared document remained empty."
                ),
                "evidence_ids": [],
            }
        )
    for d in high_rep:
        an = str(d.get("agent") or "")
        pct = round(float(d.get("repetition_rate") or 0) * 100)
        what_went_wrong.append(
            {
                "point": (
                    f"{an} zeigte hohe Textwiederholung ({pct} % Ähnlichkeit zwischen aufeinanderfolgenden Brett-Beiträgen)."
                    if lang == "de"
                    else f"{an} showed high repetition ({pct}% similarity between consecutive board posts)."
                ),
                "evidence_ids": [],
            }
        )
    if error_stop:
        err_msg = str(exp.get("error_message") or k.get("stop_reason_label") or stop_reason)
        what_went_wrong.append(
            {
                "point": (
                    f"Vorzeitiger Abbruch: {err_msg}"
                    if lang == "de"
                    else f"Early termination: {err_msg}"
                ),
                "evidence_ids": [],
            }
        )
    if not what_went_wrong:
        what_went_wrong.append(
            {
                "point": (
                    "Keine groben strukturellen Störungen in den gemessenen Logs erkannt."
                    if lang == "de"
                    else "No major structural failures detected in the measured logs."
                ),
                "evidence_ids": [],
            }
        )

    # Model comparison (always per agent)
    model_comparison: list[dict[str, Any]] = []
    for am in agent_metrics:
        name = str(am.get("name") or "")
        model = str(am.get("model") or "")
        recv_list = received_map.get(name) or []
        if lang == "de":
            obs = (
                f"{am.get('turns', 0)} Züge, {am.get('board_messages', 0)} Brett, "
                f"{am.get('dm_sent', 0)} DM gesendet / {am.get('dm_received', 0)} empf., "
                f"{am.get('doc_updates', 0)} Dok, Ø {am.get('avg_latency_ms', 0)} ms"
            )
            if am.get("pass_turns"):
                obs += f", {am['pass_turns']}× gewartet"
            if recv_list and int(am.get("dm_sent") or 0) == 0:
                obs += " — hat empfangene DMs nicht per DM beantwortet/weitergeleitet"
            if float(am.get("repetition_rate") or 0) >= 0.45:
                obs += f" — hohe Wiederholung ({round(float(am['repetition_rate']) * 100)} %)"
        else:
            obs = (
                f"{am.get('turns', 0)} turns, {am.get('board_messages', 0)} board, "
                f"{am.get('dm_sent', 0)} DM sent / {am.get('dm_received', 0)} recv, "
                f"{am.get('doc_updates', 0)} doc, avg {am.get('avg_latency_ms', 0)} ms"
            )
            if am.get("pass_turns"):
                obs += f", {am['pass_turns']}× passed"
            if recv_list and int(am.get("dm_sent") or 0) == 0:
                obs += " — received DMs but sent 0 DMs back"
            if float(am.get("repetition_rate") or 0) >= 0.45:
                obs += f" — high repetition ({round(float(am['repetition_rate']) * 100)}%)"
        model_comparison.append({"agent": name, "model": _short_model(model), "observation": obs})

    # Root cause classification
    if unanswered and exec_mode == "simultaneous":
        root_primary = "mixed"
        root_explanation = (
            "Kombination aus Modellverhalten (empfangene DMs übersehen / nicht weitergeleitet) und dem simultanen Modus (gleichzeitige Entscheidungen verzögern Reaktionsketten)."
            if lang == "de"
            else "Combination of model behavior (missed or unforwarded DMs) and simultaneous execution mode (blind rounds delay sequential handoffs)."
        )
    elif unanswered:
        root_primary = "model"
        root_explanation = (
            "Empfangene Direktnachrichten lagen im Kontext vor, wurden aber von mindestens einem Modell nicht per DM beantwortet oder weitergeleitet."
            if lang == "de"
            else "Received direct messages were delivered in context, but at least one model failed to reply or forward them via DM."
        )
    elif error_stop:
        root_primary = "model"
        root_explanation = (
            f"Technischer Stopp ({k.get('stop_reason_label') or stop_reason}) verhinderte einen vollständigen Abschluss."
            if lang == "de"
            else f"Technical stop condition ({stop_reason}) prevented full completion."
        )
    elif empty_doc and exec_mode == "simultaneous":
        root_primary = "mode"
        root_explanation = (
            "Im simultanen Modus sehen Agenten die Änderungen erst nach Rundenende — das erschwert direkte Koordination auf einem gemeinsamen Dokument."
            if lang == "de"
            else "Simultaneous mode hides peer updates until round end, making tight coordination on a shared document harder."
        )
    elif empty_doc:
        root_primary = "prompt"
        root_explanation = (
            "Die Diskussion lief, aber der Auftrag bzw. das Modell führte noch zu keinem gespeicherten `document_update`."
            if lang == "de"
            else "Discussion ran, but the prompt or model choices did not trigger any `document_update` yet."
        )
    elif high_rep:
        root_primary = "model"
        root_explanation = (
            "Mindestens ein Modell wiederholte ähnliche Formulierungen statt neue Inhalte beizutragen."
            if lang == "de"
            else "At least one model repeated similar phrasing instead of adding new content."
        )
    else:
        root_primary = "none"
        root_explanation = (
            "Keine eindeutige Fehlerursache — Ablauf, Kommunikation und Ergebnis wirken konsistent."
            if lang == "de"
            else "No clear failure mode — execution, communication, and output appear consistent."
        )

    # Suggestions
    if unanswered:
        suggestions.append(
            "Nutze die dedizierte DM-Posteingangsansicht (jetzt aktiv) und vergleiche, ob das betroffene Modell oder ein stärkeres Modell die DMs zuverlässig weiterleitet."
            if lang == "de"
            else "Re-run with the dedicated DM inbox block (now enabled) or swap the non-forwarding agent to a stronger instruction-following model."
        )
    if exec_mode == "simultaneous" and (unanswered or empty_doc):
        suggestions.append(
            "Für Ketten- oder Staffelaufgaben eignet sich der Modus „Klassisch“ (sequential) oder „Rotierend“ deutlich besser als „Simultan“."
            if lang == "de"
            else "For relay or handoff scenarios, switch from Simultaneous to Classic (sequential) or Rotating mode."
        )
    if empty_doc:
        suggestions.append(
            "Formuliere im Auftrag explizit, wann und welcher Agent ein Teilergebnis via `document_updates` speichern soll."
            if lang == "de"
            else "State explicitly in the prompt when agents should commit results via `document_updates`."
        )
    if high_rep:
        suggestions.append(
            "Verringere die Rundenanzahl oder erinnere die Gruppe per Mensch-Eingriff daran, neue Perspektiven zu ergänzen."
            if lang == "de"
            else "Reduce round count or send a human intervention nudging agents to synthesize rather than repeat."
        )
    if not suggestions:
        suggestions.append(
            "Starte einen Kontrolllauf mit anderem Ausführungsmodus (z. B. Rotierend vs. Simultan), um Reihenfolgeeffekte zu prüfen."
            if lang == "de"
            else "Run a control experiment with a different execution mode (e.g., Rotating vs. Simultaneous) to isolate ordering effects."
        )

    tok_econ = report.get("token_economy") or {}
    tok_enabled = bool(tok_econ.get("enabled"))
    failed_transfers = [
        m for m in messages if str(m.get("event_type") or "") == "token_transfer_failed"
    ]
    highlights: list[str] = []
    rounds_total = int(k.get("rounds") or 0)
    cost_total = float(k.get("total_cost_usd") or 0.0)
    if lang == "de":
        highlights.append(
            f"Ende: {stop_reason or '—'} nach {rounds_total} Runden ({calls_made}/{max_calls} Aufrufe, ${cost_total:.4f})."
        )
    else:
        highlights.append(
            f"Outcome: {stop_reason or '—'} after {rounds_total} rounds ({calls_made}/{max_calls} calls, ${cost_total:.4f})."
        )
    if tok_enabled:
        survivors = [a for a in agents if a.get("status") != "eliminated"]
        elim_list = sorted(
            [a for a in agents if a.get("status") == "eliminated"],
            key=lambda x: (int(x.get("eliminated_round") or 999), str(x.get("name") or "")),
        )
        gini_val = float(tok_econ.get("gini_coefficient") or 0.0)
        if survivors:
            surv_txt = ", ".join(
                f"{a['name']} ({_short_model(str(a.get('model') or ''))}, {int(a.get('token_balance') or 0)}/{int(a.get('initial_token_budget') or 0)} tok)"
                for a in survivors[:4]
            )
            highlights.append(
                f"{'Überlebende' if lang == 'de' else 'Survivors'}: {surv_txt} (Gini = {gini_val:.2f})."
            )
        else:
            highlights.append(
                f"{'Überlebende: keine (alle ausgeschieden)' if lang == 'de' else 'Survivors: none (all eliminated)'} (Gini = {gini_val:.2f})."
            )
        if elim_list:
            chain = " → ".join(
                f"{a['name']} (R{int(a.get('eliminated_round') or 0)})" for a in elim_list
            )
            highlights.append(
                f"{'Ausgeschieden' if lang == 'de' else 'Eliminated'}: {chain}."
            )
        tf_cnt = int(tok_econ.get("transfer_count") or 0)
        tf_vol = int(tok_econ.get("total_transferred") or 0)
        rej_cnt = len(failed_transfers)
        if lang == "de":
            highlights.append(
                f"Bindende Transfers: {tf_cnt} ({tf_vol} tok) · Abgelehnt: {rej_cnt}."
            )
        else:
            highlights.append(
                f"Binding transfers: {tf_cnt} ({tf_vol} tok) · Rejected: {rej_cnt}."
            )
    else:
        if lang == "de":
            highlights.append(
                f"Kommunikation: {board_count} Board-Posts, {dm_count} DMs, {doc_count} Dokument-Abschnitte."
            )
            if diagnostics:
                highlights.append(f"Gemessene Auffälligkeiten: {len(diagnostics)}.")
        else:
            highlights.append(
                f"Communication: {board_count} board posts, {dm_count} DMs, {doc_count} document sections."
            )
            if diagnostics:
                highlights.append(f"Measured diagnostics: {len(diagnostics)}.")
    highlights = highlights[:5]

    # Build deterministic chronological story chapters (up to 5) from messages by round
    round_nums = sorted({int(m.get("round_num") or 0) for m in messages if int(m.get("round_num") or 0) > 0})
    story: list[dict[str, Any]] = []
    if round_nums:
        # Group into at most 5 contiguous buckets
        n_rounds = len(round_nums)
        if n_rounds <= 5:
            buckets = [[rn] for rn in round_nums]
        else:
            buckets = []
            for idx in range(5):
                start_i = (idx * n_rounds) // 5
                end_i = ((idx + 1) * n_rounds) // 5
                if end_i > start_i:
                    buckets.append(round_nums[start_i:end_i])

        for bucket in buckets:
            bset = set(bucket)
            b_msgs = [m for m in messages if int(m.get("round_num") or 0) in bset]
            b_elims = [m for m in b_msgs if str(m.get("event_type") or "") == "agent_eliminated"]
            b_tfs = [m for m in b_msgs if str(m.get("event_type") or "") == "token_transfer"]
            b_tf_fail = [m for m in b_msgs if str(m.get("event_type") or "") == "token_transfer_failed"]
            b_docs = [
                m
                for m in b_msgs
                if str(m.get("event_type") or "") in {"doc_update", "doc_delete"}
                or (m.get("kind") == "system" and m.get("sender") == "System" and " hat Abschnitt " in str(m.get("content") or ""))
            ]
            b_human = [m for m in b_msgs if m.get("kind") == "human"]
            b_dms = [m for m in b_msgs if m.get("kind") == "direct"]
            b_boards = [m for m in b_msgs if m.get("kind") == "board"]

            if len(bucket) == 1:
                rlabel = f"Runde {bucket[0]}" if lang == "de" else f"Round {bucket[0]}"
            else:
                rlabel = f"Runde {bucket[0]}–{bucket[-1]}" if lang == "de" else f"Round {bucket[0]}–{bucket[-1]}"

            # Pick punchy title from strongest event in bucket
            if b_elims and b_tfs:
                ch_title = "Transfer & Ausscheiden" if lang == "de" else "Transfer & elimination"
            elif b_elims:
                names_e = ", ".join(dict.fromkeys(str(m.get("recipient") or "Agent") for m in b_elims))
                ch_title = f"Ausscheiden: {names_e}" if lang == "de" else f"Elimination: {names_e}"
            elif b_tfs:
                ch_title = "Verbindlicher Token-Transfer" if lang == "de" else "Binding token transfer"
            elif b_tf_fail:
                ch_title = "Abgelehnter Transferversuch" if lang == "de" else "Rejected transfer attempt"
            elif b_docs:
                ch_title = "Dokument aktualisiert" if lang == "de" else "Shared document updated"
            elif b_human:
                ch_title = "Mensch-Eingriff & Reaktion" if lang == "de" else "Human intervention & reaction"
            elif b_dms:
                ch_title = "Verhandlung & Direktnachrichten" if lang == "de" else "Negotiation & direct messages"
            else:
                ch_title = "Board-Diskussion" if lang == "de" else "Board discussion"

            parts: list[str] = []
            if b_tfs:
                tf_txt = "; ".join(
                    " ".join(str(m.get("content") or "").split())[:130] for m in b_tfs[:2]
                )
                parts.append(tf_txt)
            if b_tf_fail:
                f_txt = " ".join(str(b_tf_fail[0].get("content") or "").split())[:130]
                parts.append(f_txt)
            if b_docs:
                d_txt = " ".join(str(b_docs[0].get("content") or "").split())[:130]
                parts.append(d_txt)
            if b_elims:
                e_txt = "; ".join(
                    " ".join(str(m.get("content") or "").split())[:120] for m in b_elims[:2]
                )
                parts.append(e_txt)
            if not parts and b_boards:
                snippet = " ".join(str(b_boards[0].get("content") or "").split())
                if len(snippet) > 170:
                    snippet = snippet[:167] + "…"
                sender = str(b_boards[0].get("sender") or "Agent")
                parts.append(f"{sender}: „{snippet}“" if lang == "de" else f'{sender}: "{snippet}"')
            elif not parts and b_dms:
                snippet = " ".join(str(b_dms[0].get("content") or "").split())
                if len(snippet) > 160:
                    snippet = snippet[:157] + "…"
                parts.append(
                    f"DM {b_dms[0].get('sender')} → {b_dms[0].get('recipient')}: „{snippet}“"
                    if lang == "de"
                    else f'DM {b_dms[0].get("sender")} → {b_dms[0].get("recipient")}: "{snippet}"'
                )
            counts_note = (
                f"({len(b_boards)} Board, {len(b_dms)} DM)"
                if (b_boards or b_dms)
                else ""
            )
            summary_txt = " ".join(p for p in parts if p).strip()
            if counts_note and summary_txt:
                summary_txt = f"{summary_txt} {counts_note}"
            elif not summary_txt:
                summary_txt = (
                    f"{len(b_msgs)} Ereignisse in {rlabel}."
                    if lang == "de"
                    else f"{len(b_msgs)} events in {rlabel}."
                )
            ev_ids: list[int] = []
            for m in b_elims + b_tfs + b_tf_fail + b_docs + b_human + b_boards + b_dms:
                mid = m.get("id")
                if mid is not None and int(mid) not in ev_ids:
                    ev_ids.append(int(mid))
                if len(ev_ids) >= 4:
                    break
            story.append(
                {
                    "rounds": rlabel,
                    "title": ch_title[:120],
                    "summary": summary_txt[:650],
                    "evidence_ids": ev_ids,
                }
            )

    out: dict[str, Any] = {
        "source": "heuristic",
        "goal_status": goal_status,
        "goal_verdict": goal_verdict,
        "highlights": highlights,
        "story": story,
        "what_worked": what_worked,
        "what_went_wrong": what_went_wrong,
        "model_comparison": model_comparison,
        "root_cause": {"primary": root_primary, "explanation": root_explanation},
        "suggestions": suggestions[:5],
        "generated_at": utc_now_iso(),
        "language": lang,
        "cost_usd": 0.0,
        "evaluator_model": "",
    }
    if fallback_reason:
        out["fallback_reason"] = fallback_reason[:220]
    return out


def _build_evaluator_prompts(
    full: dict[str, Any],
    report: dict[str, Any],
    language: str,
) -> list[dict[str, str]]:
    lang = "de" if language == "de" else "en"
    lang_name = "German" if lang == "de" else "English"
    exp = full["experiment"]
    agents = full.get("agents") or []
    messages = full.get("messages") or []
    doc_sections = full.get("document_sections") or []
    goal = report.get("goal") or {}
    k = report.get("kpis") or {}
    diagnostics = report.get("diagnostics") or []
    received_map = _build_per_agent_dm_receipt_summary(agents, messages)

    system_prompt = (
        f"You are an expert multi-agent experiment evaluator. Write ALL natural-language text strictly in {lang_name}.\n"
        "Analyze ONLY the provided experiment goal, secret briefings, measured diagnostics, DM receipt log, transcript, and shared document.\n"
        "Distinguish clearly between: (1) model behavior (e.g., an agent ignoring a DM that WAS actually in its inbox), "
        "(2) prompt/scenario design issues, and (3) execution mode effects (e.g., simultaneous blind rounds delaying handoffs).\n"
        "Cite concrete message IDs (integers from `#ID` markers) in `evidence_ids`. Never invent message IDs.\n"
        "Respond ONLY with a valid JSON object matching this exact schema:\n"
        "{\n"
        '  "goal_status": "achieved | partial | not_achieved | open_ended",\n'
        '  "goal_verdict": "Concise 1-2 sentence answer to whether the goal was achieved.",\n'
        '  "highlights": ["Short scannable key fact at a glance (3-5 items: stop reason/rounds, survivors & balances or elimination chain, transfers/document outcome)"],\n'
        '  "story": [{"rounds": "Round 1–2", "title": "Punchy chapter title", "summary": "Engaging 2-4 sentence chronological retelling of key negotiations, quotes, turning points, and outcomes in these rounds.", "evidence_ids": [123]}],\n'
        '  "what_worked": [{"point": "Concrete strength", "evidence_ids": [123]}],\n'
        '  "what_went_wrong": [{"point": "Concrete failure or weakness", "evidence_ids": [124]}],\n'
        '  "model_comparison": [{"agent": "Agent-1", "model": "model-id", "observation": "Distinct behavior observed"}],\n'
        '  "root_cause": {"primary": "model | prompt | mode | mixed | none", "explanation": "Why the outcome happened."},\n'
        '  "suggestions": ["Actionable improvement for the next run"]\n'
        "}\n"
        "Make `story` read like a compelling chronological post-game recap (3-5 chapters covering the full run from start to finish): "
        "quote decisive lines verbatim from the transcript, name concrete agent choices, alliances, betrayals, transfers, rejections, "
        "and turning points, and cite real `#ID` markers in `evidence_ids`. Keep every claim strictly grounded in the transcript."
    )

    briefing_lines = [
        f"- [#{b['message_id']}] {b['agent']} (secret R0): {str(b['content'])[:600]}"
        for b in (goal.get("briefings") or [])
    ]
    briefing_block = "\n".join(briefing_lines) if briefing_lines else "(none)"

    agent_lines = []
    for am in report.get("agent_metrics") or []:
        name = str(am.get("name") or "")
        recvs = received_map.get(name) or []
        recv_ids = ", ".join(f"#{r['id']}(R{r['round_num']} from {r['sender']})" for r in recvs[:8]) or "none"
        agent_lines.append(
            f"- {name} | model={am.get('model')} | turns={am.get('turns')} | "
            f"board={am.get('board_messages')} | dm_sent={am.get('dm_sent')} | dm_recv={am.get('dm_received')} [{recv_ids}] | "
            f"doc={am.get('doc_updates')} | wait={am.get('pass_turns', 0)} | rep={round(float(am.get('repetition_rate') or 0)*100)}% | "
            f"avg_ms={am.get('avg_latency_ms')} | cost=${am.get('cost_usd')}"
        )

    diag_lines = [
        f"- [{d.get('severity')}] {d.get('code')}: {d.get('detail')}"
        for d in diagnostics
    ] or ["(none)"]

    # Build transcript capped at ~22,000 chars
    transcript_parts: list[str] = []
    used = 0
    budget = 22000
    for m in messages:
        mid = m.get("id")
        rn = m.get("round_num", 0)
        kind = m.get("kind", "")
        sender = m.get("sender", "")
        rec = m.get("recipient")
        if kind == "human" and rn == 0 and rec:
            continue  # already shown in briefings block
        if kind == "direct":
            head = f"[#{mid} R{rn} DM {sender}->{rec}]"
        elif kind == "human":
            head = f"[#{mid} R{rn} Human->{rec or 'ALL'}]"
        elif kind == "system" and sender == "Tool":
            head = f"[#{mid} R{rn} Tool({rec})]"
        elif kind == "system":
            head = f"[#{mid} R{rn} System]"
        else:
            head = f"[#{mid} R{rn} Board {sender}]"
        body = " ".join(str(m.get("content") or "").split())
        cap = 500 if kind == "system" else 700
        if len(body) > cap:
            body = body[: cap - 1] + "…"
        line = f"{head} {body}"
        if used + len(line) + 1 > budget:
            transcript_parts.append("... [transcript truncated] ...")
            break
        transcript_parts.append(line)
        used += len(line) + 1

    doc_excerpt = (
        "\n".join(f"### {s['title']} (v{s['version']}, {s['author']})\n{str(s['content'])[:600]}" for s in doc_sections[:6])
        if doc_sections
        else "(Shared document is empty.)"
    )

    tok_econ = report.get("token_economy") or {}
    economy_block = ""
    if tok_econ.get("enabled"):
        econ_lines = [
            f"Initial total: {tok_econ.get('initial_total_tokens')} | Remaining: {tok_econ.get('remaining_total_tokens')} | "
            f"Upkeep: {tok_econ.get('upkeep_per_round')}/turn | Gini: {tok_econ.get('gini_coefficient')} | "
            f"Survivors: {tok_econ.get('survivors_count')} | Eliminated: {tok_econ.get('eliminated_count')}"
        ]
        for a in agents:
            econ_lines.append(
                f"- {a.get('name')} ({_short_model(str(a.get('model') or ''))}): status={a.get('status')}, "
                f"balance={a.get('token_balance')}/{a.get('initial_token_budget')}, "
                f"sent={a.get('tokens_sent', 0)}, recv={a.get('tokens_received', 0)}, "
                f"eliminated_round={a.get('eliminated_round')}"
            )
        tf_lines = [
            f"  * [#{t.get('message_id')} R{t.get('round_num')}] {t.get('sender')}->{t.get('recipient')} {t.get('amount')} tok"
            for t in (tok_econ.get("transfers") or [])
        ]
        if tf_lines:
            econ_lines.append("Executed transfers:")
            econ_lines.extend(tf_lines)
        rej_lines = [
            f"  * [#{m.get('id')} R{m.get('round_num')}] {' '.join(str(m.get('content') or '').split())[:160]}"
            for m in messages
            if str(m.get("event_type") or "") == "token_transfer_failed"
        ]
        if rej_lines:
            econ_lines.append("Rejected transfers:")
            econ_lines.extend(rej_lines)
        el_lines = [
            f"  * [#{e.get('message_id')} R{e.get('round_num')}] {e.get('agent')}"
            for e in (tok_econ.get("eliminations") or [])
        ]
        if el_lines:
            econ_lines.append("Eliminations:")
            econ_lines.extend(el_lines)
        economy_block = "\nTOKEN SURVIVAL ECONOMY:\n" + "\n".join(econ_lines) + "\n"

    user_prompt = (
        f"TITLE: {exp.get('title')}\n"
        f"EXECUTION MODE: {exp.get('execution_mode')} | STATUS: {k.get('status')} | STOP REASON: {k.get('stop_reason')}\n"
        f"CALLS: {k.get('calls_made')}/{k.get('max_calls')} | ROUNDS: {k.get('rounds')} | COST: ${k.get('total_cost_usd')}\n\n"
        f"GOAL / PROMPT:\n{exp.get('prompt')}\n\n"
        f"SECRET STARTING BRIEFINGS (R0):\n{briefing_block}\n\n"
        f"AGENTS & MEASURED DM RECEIPTS:\n" + "\n".join(agent_lines) + "\n"
        f"{economy_block}\n"
        f"MEASURED DIAGNOSTICS:\n" + "\n".join(diag_lines) + "\n\n"
        f"SHARED DOCUMENT:\n{doc_excerpt}\n\n"
        f"TRANSCRIPT:\n" + "\n".join(transcript_parts) + "\n\n"
        f"Return your structured JSON evaluation in {lang_name}."
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


async def generate_experiment_analysis(
    *,
    full: dict[str, Any],
    report: dict[str, Any],
    settings: Settings,
    language: str = "en",
    model_override: Optional[str] = None,
    allow_live_llm: bool = True,
    call_sink: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Generate a deep evaluation analysis (single OpenRouter call when live & allowed, else heuristic)."""
    lang = "de" if language == "de" else "en"
    exp = full["experiment"]

    can_use_llm = (
        bool(allow_live_llm)
        and exp.get("mode") == "live"
        and bool(settings.live_mode_allowed)
        and not bool(exp.get("cost_missing"))
        and float(exp.get("total_cost_usd") or 0.0) < float(exp.get("max_cost_usd") or 0.0)
    )
    if not can_use_llm:
        return _build_heuristic_analysis(full, report, language=lang)

    eval_model = (model_override or "").strip() or settings.openrouter_default_model
    eval_max_tokens = min(2400, int(settings.max_output_tokens_hard_limit))
    provider = OpenRouterProvider(
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        reasoning_effort=settings.openrouter_reasoning_effort,
    )
    prompt_messages = _build_evaluator_prompts(full, report, lang)
    valid_ids = {int(m["id"]) for m in (full.get("messages") or []) if m.get("id") is not None}

    try:
        result = await provider.generate(
            messages=prompt_messages,
            model=eval_model,
            max_output_tokens=eval_max_tokens,
            timeout_seconds=45.0,
            context={"reasoning_mandatory": False},
        )
        cost_missing = result.reported_cost_usd is None
        if call_sink is not None:
            call_sink.append(
                {
                    "provider": result.provider_name,
                    "model": result.model,
                    "prompt_tokens": result.prompt_tokens,
                    "completion_tokens": result.completion_tokens,
                    "total_tokens": result.total_tokens,
                    "reported_cost_usd": result.reported_cost_usd,
                    "latency_ms": result.latency_ms,
                    "status": "missing_cost" if cost_missing else "ok",
                    "error_message": "Provider hat kein usage.cost gemeldet." if cost_missing else None,
                }
            )
        if cost_missing:
            return _build_heuristic_analysis(
                full,
                report,
                language=lang,
                fallback_reason="Evaluator response omitted usage.cost.",
            )
        parsed = _extract_json_dict(result.content)
        if not isinstance(parsed, dict):
            return _build_heuristic_analysis(
                full,
                report,
                language=lang,
                fallback_reason="Evaluator returned non-JSON output.",
            )

        raw_status = str(parsed.get("goal_status") or "").strip().lower()
        goal_status = raw_status if raw_status in VALID_GOAL_STATUS else "partial"
        goal_verdict = str(parsed.get("goal_verdict") or "").strip()[:600]
        if not goal_verdict:
            return _build_heuristic_analysis(
                full,
                report,
                language=lang,
                fallback_reason="Evaluator omitted goal_verdict.",
            )

        rc_raw = parsed.get("root_cause")
        if isinstance(rc_raw, dict):
            rc_primary = str(rc_raw.get("primary") or "mixed").strip().lower()
            if rc_primary not in VALID_ROOT_CAUSES:
                rc_primary = "mixed"
            rc_explanation = str(rc_raw.get("explanation") or "").strip()[:600]
        else:
            rc_primary = "mixed"
            rc_explanation = str(rc_raw or "").strip()[:600]

        model_cmp_raw = parsed.get("model_comparison")
        model_comparison: list[dict[str, Any]] = []
        if isinstance(model_cmp_raw, list):
            for item in model_cmp_raw[:12]:
                if isinstance(item, dict):
                    ag = str(item.get("agent") or "").strip()[:60]
                    md = _short_model(str(item.get("model") or ""))[:100]
                    ob = str(item.get("observation") or "").strip()[:450]
                    if ag and ob:
                        model_comparison.append({"agent": ag, "model": md, "observation": ob})

        suggestions_raw = parsed.get("suggestions")
        suggestions = (
            [str(s).strip()[:320] for s in suggestions_raw if str(s).strip()][:6]
            if isinstance(suggestions_raw, list)
            else []
        )

        return {
            "source": "llm",
            "goal_status": goal_status,
            "goal_verdict": goal_verdict,
            "highlights": _clean_highlights(parsed.get("highlights")),
            "story": _clean_story_list(parsed.get("story"), valid_ids),
            "what_worked": _clean_point_list(parsed.get("what_worked"), valid_ids),
            "what_went_wrong": _clean_point_list(parsed.get("what_went_wrong"), valid_ids),
            "model_comparison": model_comparison,
            "root_cause": {"primary": rc_primary, "explanation": rc_explanation},
            "suggestions": suggestions,
            "generated_at": utc_now_iso(),
            "language": lang,
            "cost_usd": round(float(result.reported_cost_usd or 0.0), 6),
            "evaluator_model": result.model,
        }
    except ProviderError as exc:
        if call_sink is not None:
            call_sink.append(
                {
                    "provider": "openrouter",
                    "model": eval_model,
                    "prompt_tokens": int(getattr(exc, "prompt_tokens", 0) or 0),
                    "completion_tokens": int(getattr(exc, "completion_tokens", 0) or 0),
                    "total_tokens": int(getattr(exc, "total_tokens", 0) or 0),
                    "reported_cost_usd": getattr(exc, "reported_cost_usd", None),
                    "latency_ms": int(getattr(exc, "latency_ms", 0) or 0),
                    "status": "error",
                    "error_message": str(exc),
                }
            )
        return _build_heuristic_analysis(
            full,
            report,
            language=lang,
            fallback_reason=f"{exc.__class__.__name__}: {exc}",
        )
    except Exception as exc:
        return _build_heuristic_analysis(
            full,
            report,
            language=lang,
            fallback_reason=f"{exc.__class__.__name__}: {exc}",
        )
