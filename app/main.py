from __future__ import annotations

import asyncio
import html
import json
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.analytics import build_experiment_report, compute_agent_roles, render_experiment_report_html
from app.config import Settings, get_settings
from app.db import Database
from app.models import (
    ContinueExperimentRequest,
    CreateExperimentRequest,
    EstimateCostRequest,
    ForkExperimentRequest,
    GenerateAnalysisRequest,
    HumanMessageRequest,
    StepExperimentRequest,
    UpdateExperimentRequest,
)
from app.orchestrator import ExperimentManager
from app.pricing import DEFAULT_MIX_MODELS, ModelCatalog

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _render_inline_md(escaped_text: str) -> str:
    """Apply safe inline formatting to already HTML-escaped text."""
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped_text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", text)
    return text


def _safe_markdown_to_html(md_text: str) -> str:
    """XSS-safe minimal Markdown renderer: always escapes HTML before formatting."""
    lines = (md_text or "").replace("\r\n", "\n").split("\n")
    out: list[str] = []
    in_code = False
    code_buf: list[str] = []
    in_ul = False
    in_ol = False
    in_table = False

    def close_lists() -> None:
        nonlocal in_ul, in_ol
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False

    def close_table() -> None:
        nonlocal in_table
        if in_table:
            out.append("</tbody></table>")
            in_table = False

    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            close_lists()
            close_table()
            if in_code:
                out.append(f"<pre><code>{html.escape(chr(10).join(code_buf))}</code></pre>")
                code_buf = []
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            code_buf.append(raw_line)
            continue

        if not stripped:
            close_lists()
            close_table()
            continue

        # Table rows
        if stripped.startswith("|") and stripped.endswith("|") and "|" in stripped[1:-1]:
            close_lists()
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                continue
            if not in_table:
                in_table = True
                ths = "".join(f"<th>{_render_inline_md(html.escape(c))}</th>" for c in cells)
                out.append(f"<table><thead><tr>{ths}</tr></thead><tbody>")
            else:
                tds = "".join(f"<td>{_render_inline_md(html.escape(c))}</td>" for c in cells)
                out.append(f"<tr>{tds}</tr>")
            continue
        else:
            close_table()

        h_match = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if h_match:
            close_lists()
            level = len(h_match.group(1))
            out.append(f"<h{level}>{_render_inline_md(html.escape(h_match.group(2)))}</h{level}>")
            continue

        ul_match = re.match(r"^[-*•]\s+(.*)$", stripped)
        if ul_match:
            if in_ol:
                out.append("</ol>")
                in_ol = False
            if not in_ul:
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{_render_inline_md(html.escape(ul_match.group(1)))}</li>")
            continue

        ol_match = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if ol_match:
            if in_ul:
                out.append("</ul>")
                in_ul = False
            if not in_ol:
                out.append("<ol>")
                in_ol = True
            out.append(f"<li>{_render_inline_md(html.escape(ol_match.group(1)))}</li>")
            continue

        close_lists()
        out.append(f"<p>{_render_inline_md(html.escape(stripped))}</p>")

    if in_code:
        out.append(f"<pre><code>{html.escape(chr(10).join(code_buf))}</code></pre>")
    close_lists()
    close_table()
    return "\n".join(out)


def _render_shared_document_markdown(full: dict[str, Any]) -> str:
    exp = full["experiment"]
    sections = full.get("document_sections") or []
    lines = [f"# {exp['title']}", ""]
    if not sections:
        lines.append("*(This experiment does not contain any sections in the Shared Document yet.)*")
        return "\n".join(lines) + "\n"
    for sec in sections:
        lines.extend([f"## {sec['title']}", "", sec["content"].strip(), ""])
    return "\n".join(lines).rstrip() + "\n"


def _render_shared_document_html(full: dict[str, Any]) -> str:
    exp = full["experiment"]
    sections = full.get("document_sections") or []
    body_parts: list[str] = [
        f"<h1>{html.escape(exp['title'])}</h1>",
        f"<p class='meta'>Exported from Agentarium · Model: {html.escape(exp['model'])} · "
        f"Sections: {len(sections)}</p>",
    ]
    if not sections:
        body_parts.append("<p><em>No sections in the Shared Document yet.</em></p>")
    for sec in sections:
        rendered = _safe_markdown_to_html(sec["content"])
        body_parts.append(
            f"<section class='doc-sec'>"
            f"<h2>{html.escape(sec['title'])}</h2>"
            f"<div class='sec-meta'>{html.escape(sec['author'])} · Version {int(sec['version'])}</div>"
            f"{rendered}"
            f"</section>"
        )
    inner = "\n".join(body_parts)
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(exp['title'])}</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:860px;margin:2rem auto;padding:0 1.25rem;line-height:1.65;color:#111827;background:#ffffff;}"
        "h1{border-bottom:2px solid #e5e7eb;padding-bottom:.4rem;}"
        "h2{margin-top:2rem;color:#1e3a8a;border-bottom:1px solid #e5e7eb;padding-bottom:.25rem;}"
        ".meta,.sec-meta{color:#6b7280;font-size:.85rem;margin-top:-.4rem;margin-bottom:.9rem;}"
        "pre{background:#0f172a;color:#e2e8f0;padding:1rem;border-radius:8px;overflow-x:auto;font-size:.9rem;}"
        "code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;background:#f1f5f9;padding:.1rem .35rem;border-radius:4px;font-size:.9em;}"
        "pre code{background:transparent;padding:0;}"
        "table{border-collapse:collapse;width:100%;margin:1rem 0;}"
        "th,td{border:1px solid #cbd5e1;padding:.5rem .7rem;text-align:left;}"
        "th{background:#f8fafc;}"
        "ul,ol{padding-left:1.5rem;}"
        "</style></head><body>"
        f"{inner}"
        "</body></html>\n"
    )


def _build_network_payload(
    full: dict[str, Any],
    max_round: Optional[int] = None,
    round_num: Optional[int] = None,
) -> dict[str, Any]:
    """Build measured communication graph (edges & counts strictly from observed events)."""
    exp = full["experiment"]
    agents = full.get("agents") or []
    all_messages = full.get("messages") or []
    doc_sections = full.get("document_sections") or []

    max_round_available = max(
        [int(exp.get("current_round") or 0)] + [int(m.get("round_num") or 0) for m in all_messages]
    )
    if round_num is not None:
        messages = [m for m in all_messages if int(m.get("round_num") or 0) == int(round_num)]
    elif max_round is not None:
        messages = [m for m in all_messages if int(m.get("round_num") or 0) <= int(max_round)]
    else:
        messages = list(all_messages)

    agent_names = {a["name"] for a in agents}
    stats: dict[str, dict[str, int]] = {
        a["name"]: {
            "messages_sent": 0,
            "dm_sent": 0,
            "dm_received": 0,
            "doc_updates": 0,
            "tool_calls": 0,
        }
        for a in agents
    }

    edge_map: dict[tuple[str, str, str], dict[str, Any]] = {}

    def add_edge(source: str, target: str, kind: str, msg_id: int, round_num: int) -> None:
        key = (source, target, kind)
        entry = edge_map.get(key)
        if entry is None:
            entry = {
                "source": source,
                "target": target,
                "kind": kind,
                "count": 0,
                "last_round": 0,
                "message_ids": [],
            }
            edge_map[key] = entry
        entry["count"] += 1
        entry["last_round"] = max(entry["last_round"], int(round_num or 0))
        entry["message_ids"].append(msg_id)

    board_count = 0
    dm_count = 0
    doc_count = 0
    tool_count = 0
    human_count = 0
    transfer_count = 0

    for m in messages:
        mid = int(m.get("id") or 0)
        rnum = int(m.get("round_num") or 0)
        sender = str(m.get("sender") or "")
        recipient = m.get("recipient")
        kind = str(m.get("kind") or "")
        event_type = str(m.get("event_type") or "")
        content = str(m.get("content") or "")

        if event_type == "token_transfer" and sender in agent_names and recipient in agent_names:
            transfer_count += 1
            add_edge(sender, recipient, "transfer", mid, rnum)
            m_amt = re.search(r"transferred\s+(\d+)\s+tokens", content)
            if m_amt:
                entry = edge_map[(sender, recipient, "transfer")]
                entry["tokens_total"] = int(entry.get("tokens_total") or 0) + int(m_amt.group(1))
        elif kind == "board" and sender in agent_names:
            board_count += 1
            stats[sender]["messages_sent"] += 1
            add_edge(sender, "board", "board", mid, rnum)
        elif kind == "direct" and sender in agent_names and recipient in agent_names:
            dm_count += 1
            stats[sender]["messages_sent"] += 1
            stats[sender]["dm_sent"] += 1
            stats[recipient]["dm_received"] += 1
            add_edge(sender, recipient, "direct", mid, rnum)
        elif event_type == "briefing" or kind == "human":
            human_count += 1
            if recipient and recipient in agent_names:
                add_edge("human", recipient, "human", mid, rnum)
            else:
                add_edge("human", "board", "human", mid, rnum)
        elif event_type == "tool_call" or (kind == "system" and sender == "Tool"):
            tool_count += 1
            if recipient and recipient in agent_names:
                stats[recipient]["tool_calls"] += 1
                add_edge(recipient, "tools", "tool", mid, rnum)
        elif event_type in {"doc_update", "doc_delete"} or (kind == "system" and sender == "System" and " hat Abschnitt " in content):
            author = str(recipient) if (event_type in {"doc_update", "doc_delete"} and recipient in agent_names) else content.split(" hat Abschnitt ", 1)[0].strip()
            if author in agent_names:
                doc_count += 1
                stats[author]["doc_updates"] += 1
                add_edge(author, "document", "document", mid, rnum)

    roles = compute_agent_roles(agents, messages)
    nodes: list[dict[str, Any]] = []
    for a in agents:
        st = stats[a["name"]]
        r_info = roles.get(a["name"]) or {}
        nodes.append(
            {
                "id": a["name"],
                "label": a["name"],
                "type": "agent",
                "color": a.get("color", "#8B83FF"),
                "status": a.get("status", "waiting"),
                "model": a.get("model", ""),
                "turns_completed": int(a.get("turns_completed") or 0),
                "token_balance": a.get("token_balance"),
                "initial_token_budget": a.get("initial_token_budget"),
                "tokens_sent": int(a.get("tokens_sent") or 0),
                "tokens_received": int(a.get("tokens_received") or 0),
                "eliminated_round": a.get("eliminated_round"),
                "role": r_info.get("role"),
                "in_degree": r_info.get("in_degree", 0),
                "out_degree": r_info.get("out_degree", 0),
                "send_receive_ratio": r_info.get("send_receive_ratio", 0.0),
                "betweenness": r_info.get("betweenness", 0.0),
                "centrality": r_info.get("centrality", 0.0),
                **st,
            }
        )
    nodes.append({"id": "board", "label": "Board", "type": "board", "count": board_count + human_count})
    nodes.append({"id": "document", "label": "Document", "type": "document", "count": len(doc_sections), "updates": doc_count})
    nodes.append({"id": "human", "label": "Human", "type": "human", "count": human_count})
    if str(exp.get("sandbox_env") or "none") != "none" or tool_count > 0:
        nodes.append({"id": "tools", "label": "Tools", "type": "tools", "count": tool_count})

    total_comm = board_count + dm_count
    dm_ratio = round(dm_count / total_comm, 3) if total_comm > 0 else 0.0

    return {
        "nodes": nodes,
        "edges": list(edge_map.values()),
        "summary": {
            "total_messages": len(messages),
            "board_messages": board_count,
            "direct_messages": dm_count,
            "doc_updates": doc_count,
            "tool_calls": tool_count,
            "human_messages": human_count,
            "token_transfers": transfer_count,
            "dm_ratio": dm_ratio,
            "max_round_available": max_round_available,
            "max_round_filter": max_round,
            "round_filter": round_num,
            "note": "Measured communication links (no AI interpretation)",
        },
    }


def _render_markdown_export(full: dict[str, Any]) -> str:
    exp = full["experiment"]
    agents = full["agents"]
    messages = full["messages"]
    calls = full["model_calls"]
    sections = full.get("document_sections") or []

    mode_display = (
        "OFFLINE DEMO"
        if exp["mode"] == "demo"
        else ("LOCAL LLM" if exp["mode"] == "local" else "LIVE (OpenRouter)")
    )
    lines = [
        f"# {exp['title']}",
        "",
        f"- **Experiment ID:** `{exp['id']}`",
        f"- **Mode:** `{mode_display}`",
        f"- **Model:** `{exp['model']}`",
        f"- **Status:** `{exp['status']}`" + (f" ({exp['stop_reason']})" if exp.get("stop_reason") else ""),
        f"- **Model Calls:** {exp['calls_made']} / {exp['max_calls']}",
        f"- **Tokens:** {exp['total_tokens']} (Prompt: {exp['prompt_tokens']}, Completion: {exp['completion_tokens']})",
        f"- **Reported Cost:** ${exp['total_cost_usd']:.6f} / Limit ${exp['max_cost_usd']:.2f}",
        f"- **Cost Report Missing:** {'Yes' if exp.get('cost_missing') else 'No'}",
        f"- **Created:** {exp['created_at']}",
    ]
    if exp.get("sandbox_env") and exp.get("sandbox_env") != "none":
        if exp["sandbox_env"] == "web_research":
            mode_label = "Demo simulated" if exp.get("mode") == "demo" else "Live, GET only"
            lines.append(f"- **Tool Mode:** `web_research` (Read-Only Allowlist, {mode_label})")
        else:
            lines.append(f"- **Virtual Environment (Pseudo-Tools):** `{exp['sandbox_env']}` (100% simulated)")
    if exp.get("error_message"):
        lines.append(f"- **Note/Error:** {exp['error_message']}")

    if exp.get("token_budget_enabled"):
        lines.extend(
            [
                "",
                "## Token Survival Economy",
                "",
                f"- **Default Starting Budget:** {int(exp.get('initial_token_budget') or 2400)} tokens",
                f"- **Upkeep / Turn:** {int(exp.get('token_upkeep_per_round') or 0)} tokens",
                "",
                "| Agent | Status | Initial | Balance | Sent | Received | Eliminated Round |",
                "|-------|--------|---------|---------|------|----------|------------------|",
            ]
        )
        for a in agents:
            elim_r = f"R{a['eliminated_round']}" if a.get("eliminated_round") is not None else "—"
            lines.append(
                f"| {a['name']} | {a['status']} | {a.get('initial_token_budget') if a.get('initial_token_budget') is not None else '—'} "
                f"| {a.get('token_balance') if a.get('token_balance') is not None else '—'} "
                f"| {int(a.get('tokens_sent') or 0)} | {int(a.get('tokens_received') or 0)} | {elim_r} |"
            )

    lines.extend(["", "## Experiment Objective", "", exp["prompt"], "", "## Shared Document", ""])
    if not sections:
        lines.extend(["*(No sections saved yet.)*", ""])
    else:
        for sec in sections:
            lines.extend(
                [
                    f"### {sec['title']} *(v{sec['version']}, {sec['author']})*",
                    "",
                    sec["content"].strip(),
                    "",
                ]
            )

    lines.extend(["## Message Log", ""])
    for m in messages:
        if m["kind"] == "direct":
            header = f"### [Round {m['round_num']}] {m['sender']} → {m['recipient']} *(Direct Message)*"
        elif m["kind"] == "human":
            target = m.get("recipient") or "All"
            suffix = " *(private direct message)*" if m.get("recipient") else ""
            header = f"### [Round {m['round_num']}] Human → {target}{suffix}"
        elif m["kind"] == "system" and m.get("sender") == "Tool":
            tool_label = "Web Research Tool" if str(m.get("content") or "").startswith("[WEB-TOOL") else "Pseudo-Tool"
            header = f"### [Round {m['round_num']}] {tool_label} ({m.get('recipient') or 'Agent'})"
            lines.extend([header, f"*{m['created_at']}*", "", "```text", m["content"], "```", ""])
            continue
        elif m["kind"] == "system":
            header = f"### [System] Round {m['round_num']}"
        else:
            header = f"### [Round {m['round_num']}] {m['sender']}"
        lines.extend([header, f"*{m['created_at']}*", "", m["content"], ""])

    lines.extend(["## Individual Working Notes", ""])
    for a in agents:
        agent_model_label = f", Model: {a['model']}" if a.get("model") else ""
        lines.extend(
            [
                f"### {a['name']} (Status: {a['status']}, Turns: {a['turns_completed']}, Cost: ${a['total_cost_usd']:.6f}{agent_model_label})",
                f"**Focus:** {a['status_note'] or '—'}",
                "",
                a["working_notes"] or "*(no working notes)*",
                "",
            ]
        )

    lines.extend(["## Model Calls & Cost Log", ""])
    lines.append("| # | Round | Agent | Provider | Model | Prompt | Completion | Total | Cost (USD) | Latency (ms) | Status |")
    lines.append("|---|-------|-------|----------|--------|--------|------------|--------|--------------|-------------|--------|")
    for idx, c in enumerate(calls, start=1):
        cost_str = f"${c['reported_cost_usd']:.6f}" if c["reported_cost_usd"] is not None else "MISSING"
        lines.append(
            f"| {idx} | {c['round_num']} | {c['agent_name']} | {c['provider']} | `{c['model']}` "
            f"| {c['prompt_tokens']} | {c['completion_tokens']} | {c['total_tokens']} | {cost_str} | {c['latency_ms']} | {c['status']} |"
        )
    return "\n".join(lines) + "\n"


def create_app(settings_override: Optional[Settings] = None) -> FastAPI:
    settings = settings_override or get_settings()
    db = Database(settings.db_path)
    catalog = ModelCatalog(base_url=settings.openrouter_base_url)
    manager = ExperimentManager(db=db, settings=settings, catalog=catalog)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        db.reconcile_interrupted_experiments()
        if settings.seed_examples_on_empty_db and db.count_experiments() == 0:
            examples_dir = Path(__file__).resolve().parent / "examples"
            if examples_dir.is_dir():
                for ex_file in sorted(examples_dir.glob("*.json")):
                    try:
                        data = json.loads(ex_file.read_text(encoding="utf-8"))
                        db.import_experiment_full(data, preserve_id=True)
                    except Exception:
                        pass
        sync_task: Optional[asyncio.Task[bool]] = None
        if settings.model_catalog_auto_sync and "openrouter.ai" in settings.openrouter_base_url:
            sync_task = asyncio.create_task(catalog.refresh_from_openrouter())
        yield
        if sync_task and not sync_task.done():
            sync_task.cancel()
        active_id = manager.get_active_experiment_id()
        if active_id:
            await manager.stop_experiment(active_id)

    app = FastAPI(title="Agentarium", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    app.state.catalog = catalog
    app.state.manager = manager
    key_balance_cache: dict[str, Any] = {"ts": 0.0, "data": None}
    allowed_host_set = {"localhost", "127.0.0.1", "::1", "test", "testserver"} | {
        h.strip().lower() for h in settings.allowed_hosts if h.strip()
    }

    def _extract_hostname(raw_host: str) -> str:
        val = (raw_host or "").strip().lower()
        if not val:
            return ""
        if val.startswith("["):
            end = val.find("]")
            return val[1:end] if end != -1 else val
        if ":" in val:
            return val.split(":", 1)[0]
        return val

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def security_and_cache_middleware(request: Request, call_next):
        req_host = _extract_hostname(request.headers.get("host", ""))
        if req_host and req_host not in allowed_host_set:
            return JSONResponse(status_code=403, content={"detail": "Forbidden Host header."})

        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            sec_fetch = (request.headers.get("sec-fetch-site") or "").strip().lower()
            if sec_fetch and sec_fetch not in {"same-origin", "same-site", "none"}:
                return JSONResponse(status_code=403, content={"detail": "Cross-site request blocked."})

            origin = (request.headers.get("origin") or "").strip()
            if origin:
                origin_host = (urlparse(origin).hostname or "").strip().lower()
                if not origin_host or origin_host not in allowed_host_set or (req_host and origin_host != req_host):
                    return JSONResponse(status_code=403, content={"detail": "Cross-origin request blocked."})
            else:
                referer = (request.headers.get("referer") or "").strip()
                if referer:
                    ref_host = (urlparse(referer).hostname or "").strip().lower()
                    if ref_host and ref_host not in allowed_host_set:
                        return JSONResponse(status_code=403, content={"detail": "Cross-origin referer blocked."})

            if request.url.path.startswith("/api/"):
                raw_cl = (request.headers.get("content-length") or "").strip()
                has_body = False
                if raw_cl:
                    try:
                        has_body = int(raw_cl) > 0
                    except ValueError:
                        has_body = True
                if (request.headers.get("transfer-encoding") or "").strip():
                    has_body = True
                if has_body:
                    ctype = (request.headers.get("content-type") or "").strip().lower()
                    if not ctype.startswith("application/json"):
                        return JSONResponse(
                            status_code=415,
                            content={"detail": "Content-Type must be application/json."},
                        )

        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(
            str(STATIC_DIR / "index.html"),
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "active_experiment_id": manager.get_active_experiment_id(),
            "live_mode_allowed": settings.live_mode_allowed,
        }

    @app.get("/api/config")
    async def config() -> dict[str, Any]:
        return settings.public_config()

    @app.get("/api/key-balance")
    async def key_balance(refresh: bool = Query(default=False)) -> dict[str, Any]:
        local_runs, local_spend = db.get_live_spend_summary()
        local_spend_rounded = round(local_spend, 6)
        if not settings.openrouter_key_configured:
            return {
                "configured": False,
                "available": False,
                "limit_usd": None,
                "usage_usd": None,
                "remaining_usd": None,
                "limit_reset": None,
                "local_live_spend_usd": local_spend_rounded,
                "local_live_runs": local_runs,
                "error": None,
            }

        now = time.monotonic()
        cached = key_balance_cache.get("data")
        if not refresh and cached is not None and (now - float(key_balance_cache.get("ts") or 0.0)) < 15.0:
            out = dict(cached)
            out["local_live_spend_usd"] = local_spend_rounded
            out["local_live_runs"] = local_runs
            return out

        def _num(val: Any) -> Optional[float]:
            if val is None or isinstance(val, bool):
                return None
            try:
                f = float(val)
            except (TypeError, ValueError):
                return None
            if f != f or f < 0:
                return None
            return round(f, 6)

        try:
            transport = httpx.AsyncHTTPTransport(retries=0)
            async with httpx.AsyncClient(timeout=8.0, transport=transport) as client:
                resp = await client.get(
                    f"{settings.openrouter_base_url}/key",
                    headers={"Authorization": f"Bearer {settings.openrouter_api_key}"},
                )
            if resp.status_code != 200:
                return {
                    "configured": True,
                    "available": False,
                    "limit_usd": None,
                    "usage_usd": None,
                    "remaining_usd": None,
                    "limit_reset": None,
                    "local_live_spend_usd": local_spend_rounded,
                    "local_live_runs": local_runs,
                    "error": f"HTTP {resp.status_code}",
                }
            payload = resp.json().get("data") or {}
            if not isinstance(payload, dict):
                payload = {}
            limit_usd = _num(payload.get("limit"))
            usage_usd = _num(payload.get("usage"))
            remaining_usd = _num(payload.get("limit_remaining"))
            if remaining_usd is None and limit_usd is not None and usage_usd is not None:
                remaining_usd = round(max(0.0, limit_usd - usage_usd), 6)
            reset_raw = payload.get("limit_reset")
            limit_reset = str(reset_raw)[:40] if reset_raw is not None else None
            result = {
                "configured": True,
                "available": True,
                "limit_usd": limit_usd,
                "usage_usd": usage_usd,
                "remaining_usd": remaining_usd,
                "limit_reset": limit_reset,
                "local_live_spend_usd": local_spend_rounded,
                "local_live_runs": local_runs,
                "error": None,
            }
            key_balance_cache["ts"] = now
            key_balance_cache["data"] = dict(result)
            return result
        except Exception as exc:
            return {
                "configured": True,
                "available": False,
                "limit_usd": None,
                "usage_usd": None,
                "remaining_usd": None,
                "limit_reset": None,
                "local_live_spend_usd": local_spend_rounded,
                "local_live_runs": local_runs,
                "error": exc.__class__.__name__,
            }

    @app.get("/api/models")
    async def list_models() -> dict[str, Any]:
        return {
            "models": catalog.list_curated(),
            "default_mix_models": DEFAULT_MIX_MODELS,
            "catalog_synced": catalog.synced,
        }

    @app.post("/api/estimate")
    async def estimate_cost(payload: EstimateCostRequest) -> dict[str, Any]:
        return catalog.estimate_run_cost(
            agent_models=payload.agent_models,
            max_calls=payload.max_calls,
            max_output_tokens=payload.max_output_tokens,
            max_cost_usd=payload.max_cost_usd,
        )

    @app.get("/api/local-models")
    async def list_local_models() -> dict[str, Any]:
        if not settings.local_llm_enabled:
            return {
                "enabled": False,
                "available": False,
                "base_url": settings.local_llm_base_url,
                "default_model": settings.local_llm_default_model,
                "models": [],
                "error": None,
            }
        headers: dict[str, str] = {}
        if settings.local_llm_api_key:
            headers["Authorization"] = f"Bearer {settings.local_llm_api_key}"
        try:
            transport = httpx.AsyncHTTPTransport(retries=0)
            async with httpx.AsyncClient(timeout=3.0, transport=transport) as client:
                resp = await client.get(f"{settings.local_llm_base_url}/models", headers=headers)
            if resp.status_code != 200:
                return {
                    "enabled": True,
                    "available": False,
                    "base_url": settings.local_llm_base_url,
                    "default_model": settings.local_llm_default_model,
                    "models": [],
                    "error": f"HTTP {resp.status_code}",
                }
            payload = resp.json()
            models: list[str] = []
            if isinstance(payload, dict):
                if isinstance(payload.get("data"), list):
                    models = [str(m.get("id")) for m in payload["data"] if isinstance(m, dict) and m.get("id")]
                elif isinstance(payload.get("models"), list):
                    models = [str(m.get("name")) for m in payload["models"] if isinstance(m, dict) and m.get("name")]
            return {
                "enabled": True,
                "available": True,
                "base_url": settings.local_llm_base_url,
                "default_model": settings.local_llm_default_model,
                "models": sorted(dict.fromkeys(models)),
                "error": None,
            }
        except Exception as exc:
            return {
                "enabled": True,
                "available": False,
                "base_url": settings.local_llm_base_url,
                "default_model": settings.local_llm_default_model,
                "models": [],
                "error": exc.__class__.__name__,
            }

    @app.get("/api/experiments")
    async def list_experiments() -> dict[str, Any]:
        return {
            "experiments": [manager.enrich_experiment(e) for e in db.list_experiments()],
            "active_experiment_id": manager.get_active_experiment_id(),
        }

    @app.post("/api/experiments", status_code=201)
    async def create_and_start_experiment(payload: CreateExperimentRequest) -> dict[str, Any]:
        if payload.max_calls > settings.max_calls_hard_limit:
            raise HTTPException(
                status_code=400,
                detail=f"max_calls exceeds server hard limit ({settings.max_calls_hard_limit}).",
            )
        if payload.max_duration_seconds > settings.max_duration_seconds_hard_limit:
            raise HTTPException(
                status_code=400,
                detail=f"max_duration_seconds exceeds server hard limit ({settings.max_duration_seconds_hard_limit}s).",
            )
        if payload.max_output_tokens > settings.max_output_tokens_hard_limit:
            raise HTTPException(
                status_code=400,
                detail=f"max_output_tokens exceeds server hard limit ({settings.max_output_tokens_hard_limit}).",
            )
        if payload.max_cost_usd > settings.max_cost_usd_hard_limit:
            raise HTTPException(
                status_code=400,
                detail=f"max_cost_usd exceeds server hard limit (${settings.max_cost_usd_hard_limit:.2f}).",
            )

        if payload.mode == "live":
            if not settings.openrouter_live_enabled:
                raise HTTPException(
                    status_code=400,
                    detail="Live mode is disabled on the server (OPENROUTER_LIVE_ENABLED=false).",
                )
            if not settings.openrouter_key_configured:
                raise HTTPException(
                    status_code=400,
                    detail="No OpenRouter API key configured (OPENROUTER_API_KEY missing).",
                )
            if not payload.acknowledge_live_cost_limit:
                raise HTTPException(
                    status_code=400,
                    detail="Please confirm you are using a separate OpenRouter key with a hard credit cap (no auto-reset).",
                )
            if payload.sandbox_env == "web_research" and not settings.web_research_enabled:
                raise HTTPException(
                    status_code=400,
                    detail="Web research in live mode is disabled on the server (WEB_RESEARCH_ENABLED=false).",
                )
        elif payload.mode == "local":
            if not settings.local_llm_enabled:
                raise HTTPException(
                    status_code=400,
                    detail="Local LLM mode is disabled on the server (LOCAL_LLM_ENABLED=false).",
                )

        if payload.agent_models is not None:
            if len(payload.agent_models) != payload.agent_count or any(not m.strip() for m in payload.agent_models):
                raise HTTPException(
                    status_code=400,
                    detail=f"agent_models must contain exactly {payload.agent_count} non-empty model IDs.",
                )

        if payload.initial_agent_briefings is not None:
            if len(payload.initial_agent_briefings) > payload.agent_count:
                raise HTTPException(
                    status_code=400,
                    detail=f"initial_agent_briefings may contain at most {payload.agent_count} entries.",
                )
            if any(len(str(b or "")) > 4000 for b in payload.initial_agent_briefings):
                raise HTTPException(
                    status_code=400,
                    detail="Each private starting briefing may be at most 4000 characters long.",
                )

        if payload.initial_agent_token_budgets is not None:
            if len(payload.initial_agent_token_budgets) != payload.agent_count:
                raise HTTPException(
                    status_code=400,
                    detail=f"initial_agent_token_budgets must contain exactly {payload.agent_count} entries.",
                )
            if any(int(v) < 200 or int(v) > 50000 for v in payload.initial_agent_token_budgets):
                raise HTTPException(
                    status_code=400,
                    detail="Each agent starting token budget must be between 200 and 50000.",
                )

        try:
            full = await manager.start_experiment(
                title=payload.title,
                prompt=payload.prompt,
                mode=payload.mode,
                model=payload.model,
                agent_count=payload.agent_count,
                max_calls=payload.max_calls,
                max_duration_seconds=payload.max_duration_seconds,
                max_output_tokens=payload.max_output_tokens,
                max_cost_usd=payload.max_cost_usd,
                turn_delay_seconds=payload.turn_delay_seconds,
                pause_after_round=payload.pause_after_round,
                start_paused=payload.start_paused,
                initial_agent_briefings=payload.initial_agent_briefings,
                agent_models=payload.agent_models,
                sandbox_env=payload.sandbox_env,
                execution_mode=payload.execution_mode,
                neutral_prompt=payload.neutral_prompt,
                token_budget_enabled=payload.token_budget_enabled,
                initial_token_budget=payload.initial_token_budget,
                token_upkeep_per_round=payload.token_upkeep_per_round,
                initial_agent_token_budgets=payload.initial_agent_token_budgets,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return full

    @app.post("/api/experiments/import", status_code=201)
    async def import_experiment(request: Request) -> dict[str, Any]:
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON file.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Import JSON must be an object.")
        try:
            imported = db.import_experiment_full(payload, preserve_id=False)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        full = manager.enrich_full(imported)
        assert full is not None
        return full

    @app.get("/api/experiments/{exp_id}")
    async def get_experiment(exp_id: str) -> dict[str, Any]:
        full = manager.enrich_full(db.get_experiment_full(exp_id))
        if not full:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        return full

    @app.get("/api/experiments/{exp_id}/memory")
    async def get_experiment_memory(
        exp_id: str,
        agent: Optional[str] = Query(default=None),
        include_context: bool = Query(default=False),
    ) -> dict[str, Any]:
        if not db.get_experiment(exp_id):
            raise HTTPException(status_code=404, detail="Experiment not found.")
        snapshots = db.get_turn_snapshots(
            exp_id,
            agent_name=agent,
            include_context=include_context,
        )
        return {"snapshots": snapshots}

    @app.get("/api/experiments/{exp_id}/memory/{snapshot_id}")
    async def get_experiment_memory_snapshot(exp_id: str, snapshot_id: int) -> dict[str, Any]:
        if not db.get_experiment(exp_id):
            raise HTTPException(status_code=404, detail="Experiment not found.")
        snap = db.get_turn_snapshot(exp_id, snapshot_id)
        if not snap:
            raise HTTPException(status_code=404, detail="Memory snapshot not found.")
        return {"snapshot": snap}

    async def _do_fork(source_id: str, payload: ForkExperimentRequest) -> dict[str, Any]:
        try:
            forked = db.fork_experiment(
                source_id,
                fork_round=payload.round,
                title=payload.title,
                prompt=payload.prompt,
                model=payload.model,
                agent_models=payload.agent_models,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not forked:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        enriched = manager.enrich_full(forked)
        return {"run_id": enriched["experiment"]["id"], **enriched}

    @app.post("/api/runs/{run_id}/fork", status_code=201)
    async def fork_run_alias(run_id: str, payload: ForkExperimentRequest) -> dict[str, Any]:
        return await _do_fork(run_id, payload)

    @app.post("/api/experiments/{exp_id}/fork", status_code=201)
    async def fork_experiment_endpoint(exp_id: str, payload: ForkExperimentRequest) -> dict[str, Any]:
        return await _do_fork(exp_id, payload)

    @app.get("/api/experiments/{exp_id}/network")
    async def get_experiment_network(
        exp_id: str,
        max_round: Optional[int] = Query(default=None, ge=0),
        round_num: Optional[int] = Query(default=None, ge=0),
    ) -> dict[str, Any]:
        full = manager.enrich_full(db.get_experiment_full(exp_id))
        if not full:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        return _build_network_payload(full, max_round=max_round, round_num=round_num)

    @app.get("/api/experiments/{exp_id}/report")
    async def get_experiment_report(
        exp_id: str,
        fmt: str = Query(default="json", alias="format"),
        lang: str = Query(default="en"),
    ):
        full = manager.enrich_full(db.get_experiment_full(exp_id))
        if not full:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        resolved_lang = "de" if lang.lower() == "de" else "en"
        report = build_experiment_report(full, lang=resolved_lang)
        norm_fmt = fmt.lower()
        if norm_fmt == "html":
            short_id = exp_id[:8]
            html_doc = render_experiment_report_html(full, report, _safe_markdown_to_html, lang=resolved_lang)
            return PlainTextResponse(
                content=html_doc,
                media_type="text/html; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="report-{short_id}.html"'},
            )
        if norm_fmt == "json":
            return JSONResponse(content=report)
        raise HTTPException(status_code=400, detail="Format must be 'json' or 'html'.")

    @app.post("/api/experiments/{exp_id}/report/ai-analysis")
    async def generate_experiment_ai_analysis(
        exp_id: str,
        payload: GenerateAnalysisRequest,
    ) -> dict[str, Any]:
        exp = db.get_experiment(exp_id)
        if not exp:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        if manager.get_active_experiment_id() == exp_id or exp["status"] == "running":
            raise HTTPException(
                status_code=409,
                detail="Deep analysis is only available after completion or stop.",
            )
        allow_live = (
            exp.get("mode") == "live"
            and bool(settings.live_mode_allowed)
            and not bool(exp.get("cost_missing"))
            and float(exp.get("total_cost_usd") or 0.0) < float(exp.get("max_cost_usd") or 0.0)
        )
        analysis = await manager.run_experiment_analysis(
            exp_id,
            language=payload.language,
            model_override=payload.model,
            allow_live_llm=allow_live,
        )
        full = manager.enrich_full(db.get_experiment_full(exp_id))
        assert full is not None
        report = build_experiment_report(full)
        return {"ai_analysis": analysis, "report": report}

    @app.post("/api/experiments/{exp_id}/pause")
    async def pause_experiment(exp_id: str) -> dict[str, Any]:
        full = await manager.pause_experiment(exp_id)
        if not full:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        return full

    @app.post("/api/experiments/{exp_id}/resume")
    async def resume_experiment(exp_id: str) -> dict[str, Any]:
        full = await manager.resume_experiment(exp_id)
        if not full:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        return full

    @app.post("/api/experiments/{exp_id}/step")
    async def step_experiment(exp_id: str, payload: StepExperimentRequest) -> dict[str, Any]:
        try:
            full = await manager.step_experiment(exp_id, mode=payload.mode, agent_name=payload.agent_name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not full:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        return full

    @app.patch("/api/experiments/{exp_id}")
    async def update_experiment(exp_id: str, payload: UpdateExperimentRequest) -> dict[str, Any]:
        exp = db.get_experiment(exp_id)
        if not exp:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        updates: dict[str, Any] = {}
        if payload.title is not None:
            clean_title = payload.title.strip()
            if not clean_title:
                raise HTTPException(status_code=400, detail="Title must not be empty.")
            updates["title"] = clean_title
        if payload.is_favorite is not None:
            updates["is_favorite"] = bool(payload.is_favorite)
        if payload.is_archived is not None:
            updates["is_archived"] = bool(payload.is_archived)
        if not updates:
            raise HTTPException(status_code=400, detail="No changes provided.")
        updated = db.update_experiment(exp_id, **updates)
        assert updated is not None
        return {"experiment": manager.enrich_experiment(updated)}

    @app.post("/api/experiments/{exp_id}/continue")
    async def continue_experiment(exp_id: str, payload: ContinueExperimentRequest) -> dict[str, Any]:
        exp = db.get_experiment(exp_id)
        if not exp:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        if exp["mode"] == "live":
            if not settings.openrouter_live_enabled:
                raise HTTPException(status_code=400, detail="Live mode is disabled on the server.")
            if not settings.openrouter_key_configured:
                raise HTTPException(status_code=400, detail="No OpenRouter API key configured.")
            if not payload.acknowledge_live_cost_limit:
                raise HTTPException(
                    status_code=400,
                    detail="Please confirm continuing in live mode (check cost limit).",
                )
            if exp.get("sandbox_env") == "web_research" and not settings.web_research_enabled:
                raise HTTPException(
                    status_code=400,
                    detail="Web research in live mode is disabled on the server (WEB_RESEARCH_ENABLED=false).",
                )
        elif exp["mode"] == "local":
            if not settings.local_llm_enabled:
                raise HTTPException(
                    status_code=400,
                    detail="Local LLM mode is disabled on the server (LOCAL_LLM_ENABLED=false).",
                )
        try:
            full = await manager.continue_experiment(
                exp_id,
                extra_calls=payload.extra_calls,
                extra_rounds=payload.extra_rounds,
                extra_duration_seconds=payload.extra_duration_seconds,
                human_message=payload.human_message,
                recipient=payload.recipient,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return full

    @app.post("/api/experiments/{exp_id}/stop")
    async def stop_experiment(exp_id: str) -> dict[str, Any]:
        full = await manager.stop_experiment(exp_id)
        if not full:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        return full

    @app.post("/api/experiments/{exp_id}/messages", status_code=201)
    async def post_message(exp_id: str, payload: HumanMessageRequest) -> dict[str, Any]:
        try:
            msg = manager.post_human_message(exp_id, payload.content, payload.recipient)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"message": msg}

    @app.get("/api/experiments/{exp_id}/events")
    async def stream_events(exp_id: str, request: Request) -> StreamingResponse:
        if not db.get_experiment(exp_id):
            raise HTTPException(status_code=404, detail="Experiment not found.")

        queue = manager.event_bus.subscribe(exp_id)

        async def event_generator():
            try:
                # Send initial snapshot so newly connected UI is always consistent
                snapshot = manager.enrich_full(db.get_experiment_full(exp_id))
                if snapshot:
                    yield f"event: snapshot\ndata: {json.dumps(snapshot, ensure_ascii=False)}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        evt = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield f"event: {evt['type']}\ndata: {json.dumps(evt['data'], ensure_ascii=False)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                manager.event_bus.unsubscribe(exp_id, queue)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/experiments/{exp_id}/export")
    async def export_experiment(
        exp_id: str,
        fmt: str = Query(default="json", alias="format"),
    ):
        full = db.get_experiment_full(exp_id)
        if not full:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        short_id = exp_id[:8]
        if fmt.lower() == "markdown" or fmt.lower() == "md":
            md = _render_markdown_export(full)
            return PlainTextResponse(
                content=md,
                media_type="text/markdown; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="agentarium-{short_id}.md"'},
            )
        if fmt.lower() == "json":
            return JSONResponse(
                content=full,
                headers={"Content-Disposition": f'attachment; filename="agentarium-{short_id}.json"'},
            )
        raise HTTPException(status_code=400, detail="Format must be 'json' or 'markdown'.")

    @app.get("/api/experiments/{exp_id}/document")
    async def export_shared_document(
        exp_id: str,
        fmt: str = Query(default="markdown", alias="format"),
    ):
        full = db.get_experiment_full(exp_id)
        if not full:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        short_id = exp_id[:8]
        norm_fmt = fmt.lower()
        if norm_fmt in {"markdown", "md"}:
            return PlainTextResponse(
                content=_render_shared_document_markdown(full),
                media_type="text/markdown; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="document-{short_id}.md"'},
            )
        if norm_fmt == "html":
            return PlainTextResponse(
                content=_render_shared_document_html(full),
                media_type="text/html; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="document-{short_id}.html"'},
            )
        raise HTTPException(status_code=400, detail="Format must be 'markdown' or 'html'.")

    @app.delete("/api/experiments/{exp_id}")
    async def delete_experiment(exp_id: str) -> dict[str, Any]:
        exp = db.get_experiment(exp_id)
        if not exp:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        if manager.get_active_experiment_id() == exp_id or exp["status"] == "running":
            raise HTTPException(status_code=409, detail="Cannot delete a running experiment. Please stop it first.")
        db.delete_experiment(exp_id)
        return {"deleted": True, "id": exp_id}

    return app


app = create_app()
