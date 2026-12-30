from __future__ import annotations

import json
import re
from typing import Any, Optional

from app.models import DirectMessageItem, DocumentUpdateItem, ParsedAgentTurn, TokenTransferItem, ToolCallItem

JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)

_JSON_SIMPLE_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


def _extract_json_dict(raw_text: str) -> Optional[dict[str, Any]]:
    text = raw_text.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    fence_match = JSON_FENCE_RE.search(text)
    if fence_match:
        try:
            parsed = json.loads(fence_match.group(1))
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

    first = text.find("{")
    last = text.rfind("}")
    if first != -1 and last > first:
        try:
            parsed = json.loads(text[first : last + 1])
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return None


def _extract_json_string_field(text: str, key: str) -> Optional[str]:
    """Decode a JSON string field even if the closing quote is truncated at EOF."""
    match = re.search(rf'"{re.escape(key)}"\s*:\s*"', text)
    if not match:
        return None
    i = match.end()
    n = len(text)
    chars: list[str] = []
    while i < n:
        ch = text[i]
        if ch == '"':
            break
        if ch == "\\":
            if i + 1 >= n:
                break
            nxt = text[i + 1]
            if nxt in _JSON_SIMPLE_ESCAPES:
                chars.append(_JSON_SIMPLE_ESCAPES[nxt])
                i += 2
                continue
            if nxt == "u":
                if i + 6 > n:
                    break
                hex_digits = text[i + 2 : i + 6]
                try:
                    chars.append(chr(int(hex_digits, 16)))
                    i += 6
                    continue
                except ValueError:
                    chars.append(nxt)
                    i += 2
                    continue
            chars.append(nxt)
            i += 2
            continue
        chars.append(ch)
        i += 1
    return "".join(chars)


def _extract_complete_json_array_items(text: str, key: str) -> tuple[list[dict[str, Any]], str]:
    """Extract all complete JSON object items from a possibly truncated array field, plus trailing remainder."""
    match = re.search(rf'"{re.escape(key)}"\s*:\s*\[', text)
    if not match:
        return [], ""
    pos = match.end()
    n = len(text)
    decoder = json.JSONDecoder()
    items: list[dict[str, Any]] = []
    while pos < n:
        while pos < n and text[pos] in " \t\r\n,":
            pos += 1
        if pos >= n or text[pos] == "]":
            return items, ""
        if text[pos] != "{":
            return items, ""
        try:
            obj, end_pos = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            return items, text[pos:]
        if isinstance(obj, dict):
            items.append(obj)
        pos = end_pos
    return items, ""


def _extract_complete_direct_messages(text: str) -> list[dict[str, Any]]:
    """Extract all complete JSON object items from a possibly truncated direct_messages array."""
    items, _ = _extract_complete_json_array_items(text, "direct_messages")
    return items


def _recover_truncated_document_update(trailing: str) -> Optional[dict[str, Any]]:
    """Recover a single truncated document_updates entry from the trailing JSON object substring."""
    if not trailing or not trailing.lstrip().startswith("{"):
        return None
    sec_key = _extract_json_string_field(trailing, "section_key")
    if not sec_key:
        return None
    mode = (_extract_json_string_field(trailing, "mode") or "replace").strip().lower()
    content = _extract_json_string_field(trailing, "content") or ""
    find_str = _extract_json_string_field(trailing, "find") or ""
    replace_with = _extract_json_string_field(trailing, "replace_with") or ""
    if mode != "delete" and not content.strip() and not (mode == "patch" and find_str):
        return None
    title = _extract_json_string_field(trailing, "title") or ""
    order_match = re.search(r'"order_index"\s*:\s*(\d+)', trailing)
    order_index: Optional[int] = int(order_match.group(1)) if order_match else None
    return {
        "section_key": sec_key,
        "title": title,
        "order_index": order_index,
        "mode": mode,
        "content": content,
        "find": find_str,
        "replace_with": replace_with,
    }


def _filter_direct_messages(raw_dms: Any, agent_name: str, valid_peers: set[str]) -> list[DirectMessageItem]:
    direct_messages: list[DirectMessageItem] = []
    if isinstance(raw_dms, list):
        for item in raw_dms[:6]:
            if not isinstance(item, dict):
                continue
            target = str(item.get("to") or "").strip()
            content = str(item.get("content") or "").strip()[:2000]
            if target in valid_peers and target != agent_name and content:
                direct_messages.append(DirectMessageItem(to=target, content=content))
    return direct_messages


def _filter_document_updates(raw_updates: Any) -> list[DocumentUpdateItem]:
    updates: list[DocumentUpdateItem] = []
    if isinstance(raw_updates, list):
        for item in raw_updates[:4]:
            if not isinstance(item, dict):
                continue
            raw_key = str(item.get("section_key") or "").strip()
            norm_key = re.sub(r"[^a-z0-9_-]+", "-", raw_key.lower()).strip("-_")[:80]
            if not norm_key:
                continue
            raw_mode = str(item.get("mode") or "replace").strip().lower()
            mode = raw_mode if raw_mode in {"replace", "append", "patch", "delete"} else "replace"
            content = str(item.get("content") or "").strip()[:16000]
            find_str = str(item.get("find") or "")[:6000]
            replace_with = str(item.get("replace_with") or "")[:12000]
            if mode == "delete":
                pass
            elif mode == "patch":
                if not find_str and not content:
                    continue
            else:
                if not content:
                    continue
            title = str(item.get("title") or "").strip()[:160]
            raw_order = item.get("order_index", None)
            if raw_order is None or isinstance(raw_order, bool) or not isinstance(raw_order, (int, float)):
                order_index: Optional[int] = None
            else:
                order_index = max(0, min(9999, int(raw_order)))
            updates.append(
                DocumentUpdateItem(
                    section_key=norm_key,
                    title=title,
                    order_index=order_index,
                    mode=mode,  # type: ignore[arg-type]
                    content=content,
                    find=find_str,
                    replace_with=replace_with,
                )
            )
    return updates


def _filter_tool_calls(raw_calls: Any, allowed_tools: Optional[set[str]] = None) -> list[ToolCallItem]:
    calls: list[ToolCallItem] = []
    if isinstance(raw_calls, list):
        for item in raw_calls[:2]:
            if not isinstance(item, dict):
                continue
            tool = str(item.get("tool") or "").strip().lower()
            if not tool:
                continue
            if allowed_tools is not None and tool not in allowed_tools:
                continue
            arg = str(item.get("arg") or "").strip()[:500]
            calls.append(ToolCallItem(tool=tool, arg=arg))
    return calls


def _filter_token_transfers(raw_transfers: Any, agent_name: str, valid_peers: set[str]) -> list[TokenTransferItem]:
    transfers: list[TokenTransferItem] = []
    if isinstance(raw_transfers, list):
        for item in raw_transfers[:4]:
            if not isinstance(item, dict):
                continue
            target = str(item.get("to") or "").strip()
            if target not in valid_peers or target == agent_name:
                continue
            raw_amt = item.get("amount")
            if isinstance(raw_amt, bool) or not isinstance(raw_amt, int):
                continue
            if raw_amt < 1:
                continue
            amount = min(raw_amt, 50000)
            reason = str(item.get("reason") or "").strip()[:160]
            transfers.append(TokenTransferItem(to=target, amount=amount, reason=reason))
    return transfers


def parse_agent_output(
    raw_text: str,
    agent_name: str,
    valid_peers: set[str],
    fallback_notes: str,
    allowed_tools: Optional[set[str]] = None,
) -> ParsedAgentTurn:
    """Robustly parse structured JSON agent output with truncated-JSON recovery and plain-text fallback."""
    data = _extract_json_dict(raw_text)
    if data is None:
        # Attempt partial recovery for JSON truncated at the output token limit
        candidate = raw_text.strip()
        if candidate.startswith("```"):
            candidate = re.sub(r"^```(?:json)?\s*", "", candidate, flags=re.IGNORECASE)
        rec_board = _extract_json_string_field(candidate, "board_message")
        rec_notes = _extract_json_string_field(candidate, "working_notes")
        rec_status = _extract_json_string_field(candidate, "status_note")
        rec_dms_raw = _extract_complete_direct_messages(candidate)
        rec_tools_raw, _ = _extract_complete_json_array_items(candidate, "tool_calls")
        rec_transfers_raw, _ = _extract_complete_json_array_items(candidate, "token_transfers")
        rec_doc_raw, doc_trailing = _extract_complete_json_array_items(candidate, "document_updates")
        recovered_last_doc = _recover_truncated_document_update(doc_trailing)
        if recovered_last_doc is not None:
            rec_doc_raw.append(recovered_last_doc)

        if (
            any(x is not None for x in (rec_board, rec_notes, rec_status))
            or rec_dms_raw
            or rec_doc_raw
            or rec_tools_raw
            or rec_transfers_raw
        ):
            wants_match = re.search(r'"wants_to_continue"\s*:\s*(true|false)', candidate, re.IGNORECASE)
            wants_to_continue = True if not wants_match else (wants_match.group(1).lower() == "true")
            pass_match = re.search(r'"pass_turn"\s*:\s*(true|false)', candidate, re.IGNORECASE)
            pass_turn = bool(pass_match and pass_match.group(1).lower() == "true")
            return ParsedAgentTurn(
                board_message=(rec_board or "").strip()[:4000],
                direct_messages=_filter_direct_messages(rec_dms_raw, agent_name, valid_peers),
                document_updates=_filter_document_updates(rec_doc_raw),
                tool_calls=_filter_tool_calls(rec_tools_raw, allowed_tools),
                token_transfers=_filter_token_transfers(rec_transfers_raw, agent_name, valid_peers),
                working_notes=(rec_notes.strip()[:6000] if rec_notes is not None and rec_notes.strip() else fallback_notes),
                status_note=(rec_status.strip()[:160] if rec_status is not None and rec_status.strip() else "Recovered output (truncated JSON)"),
                wants_to_continue=wants_to_continue,
                pass_turn=pass_turn,
            )

        cleaned = raw_text.strip()
        return ParsedAgentTurn(
            board_message=cleaned[:3500],
            direct_messages=[],
            document_updates=[],
            tool_calls=[],
            working_notes=fallback_notes,
            status_note="Posted as plain text",
            wants_to_continue=True,
        )

    board_message = str(data.get("board_message") or "").strip()[:4000]
    working_notes = str(data.get("working_notes") if data.get("working_notes") is not None else fallback_notes).strip()[:6000]
    status_note = str(data.get("status_note") or "").strip()[:160]
    wants_to_continue = bool(data.get("wants_to_continue", True))
    action_raw = str(data.get("action") or "").strip().lower()
    pass_turn = bool(data.get("pass_turn", False)) or action_raw in {"wait", "pass"}
    direct_messages = _filter_direct_messages(data.get("direct_messages"), agent_name, valid_peers)
    document_updates = _filter_document_updates(data.get("document_updates"))
    tool_calls = _filter_tool_calls(data.get("tool_calls"), allowed_tools)
    token_transfers = _filter_token_transfers(data.get("token_transfers"), agent_name, valid_peers)

    return ParsedAgentTurn(
        board_message=board_message,
        direct_messages=direct_messages,
        document_updates=document_updates,
        tool_calls=tool_calls,
        token_transfers=token_transfers,
        working_notes=working_notes,
        status_note=status_note or ("Passed turn" if pass_turn else "Turn completed"),
        wants_to_continue=wants_to_continue,
        pass_turn=pass_turn,
    )
