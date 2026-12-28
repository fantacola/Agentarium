from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from app.config import AGENT_COLORS


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_note_lines(text: str) -> list[tuple[str, str]]:
    """Return order-preserving deduplicated (compare_key, display_text) pairs."""
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for raw in (text or "").replace("\r\n", "\n").split("\n"):
        stripped = raw.strip()
        if not stripped:
            continue
        cleaned = re.sub(r"^[-*•]\s+", "", stripped).strip()
        key = re.sub(r"\s+", " ", cleaned).lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append((key, cleaned))
    return out


def compute_notes_diff(before: str, after: str) -> dict[str, Any]:
    """Compute line-level added/removed items between two working_notes snapshots."""
    b_pairs = _normalize_note_lines(before)
    a_pairs = _normalize_note_lines(after)
    b_keys = {k for k, _ in b_pairs}
    a_keys = {k for k, _ in a_pairs}
    added = [disp for k, disp in a_pairs if k not in b_keys]
    removed = [disp for k, disp in b_pairs if k not in a_keys]
    unchanged_count = sum(1 for k, _ in a_pairs if k in b_keys)
    return {
        "added": added,
        "removed": removed,
        "unchanged_count": unchanged_count,
        "changed": bool(added or removed),
    }


class Database:
    """Thread-safe SQLite persistence layer for experiments, agents, messages, and calls."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS experiments (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        prompt TEXT NOT NULL,
                        mode TEXT NOT NULL CHECK(mode IN ('demo', 'live')),
                        provider TEXT NOT NULL CHECK(provider IN ('demo', 'openrouter')),
                        model TEXT NOT NULL,
                        agent_count INTEGER NOT NULL,
                        execution_mode TEXT NOT NULL DEFAULT 'sequential',
                        status TEXT NOT NULL CHECK(status IN ('idle', 'running', 'completed', 'stopped', 'error')),
                        stop_reason TEXT,
                        error_message TEXT,
                        max_calls INTEGER NOT NULL,
                        max_duration_seconds INTEGER NOT NULL,
                        max_output_tokens INTEGER NOT NULL,
                        max_cost_usd REAL NOT NULL,
                        calls_made INTEGER NOT NULL DEFAULT 0,
                        prompt_tokens INTEGER NOT NULL DEFAULT 0,
                        completion_tokens INTEGER NOT NULL DEFAULT 0,
                        total_tokens INTEGER NOT NULL DEFAULT 0,
                        total_cost_usd REAL NOT NULL DEFAULT 0.0,
                        cost_missing INTEGER NOT NULL DEFAULT 0,
                        current_round INTEGER NOT NULL DEFAULT 0,
                        active_agent TEXT,
                        created_at TEXT NOT NULL,
                        started_at TEXT,
                        ended_at TEXT
                    );

                    CREATE TABLE IF NOT EXISTS agents (
                        id TEXT PRIMARY KEY,
                        experiment_id TEXT NOT NULL,
                        name TEXT NOT NULL,
                        color TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'waiting',
                        status_note TEXT NOT NULL DEFAULT '',
                        working_notes TEXT NOT NULL DEFAULT '',
                        turns_completed INTEGER NOT NULL DEFAULT 0,
                        prompt_tokens INTEGER NOT NULL DEFAULT 0,
                        completion_tokens INTEGER NOT NULL DEFAULT 0,
                        total_cost_usd REAL NOT NULL DEFAULT 0.0,
                        last_active_at TEXT,
                        FOREIGN KEY (experiment_id) REFERENCES experiments(id) ON DELETE CASCADE,
                        UNIQUE (experiment_id, name)
                    );

                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        experiment_id TEXT NOT NULL,
                        round_num INTEGER NOT NULL DEFAULT 0,
                        sender TEXT NOT NULL,
                        recipient TEXT,
                        kind TEXT NOT NULL CHECK(kind IN ('board', 'direct', 'human', 'system')),
                        content TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (experiment_id) REFERENCES experiments(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS model_calls (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        experiment_id TEXT NOT NULL,
                        agent_name TEXT NOT NULL,
                        round_num INTEGER NOT NULL,
                        provider TEXT NOT NULL,
                        model TEXT NOT NULL,
                        prompt_tokens INTEGER NOT NULL DEFAULT 0,
                        completion_tokens INTEGER NOT NULL DEFAULT 0,
                        total_tokens INTEGER NOT NULL DEFAULT 0,
                        reported_cost_usd REAL,
                        latency_ms INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL CHECK(status IN ('ok', 'missing_cost', 'error')),
                        error_message TEXT,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (experiment_id) REFERENCES experiments(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS document_sections (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        experiment_id TEXT NOT NULL,
                        section_key TEXT NOT NULL,
                        title TEXT NOT NULL,
                        order_index INTEGER NOT NULL DEFAULT 100,
                        content TEXT NOT NULL,
                        author TEXT NOT NULL,
                        version INTEGER NOT NULL DEFAULT 1,
                        updated_at TEXT NOT NULL,
                        FOREIGN KEY (experiment_id) REFERENCES experiments(id) ON DELETE CASCADE,
                        UNIQUE (experiment_id, section_key)
                    );

                    CREATE TABLE IF NOT EXISTS agent_turn_snapshots (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        experiment_id TEXT NOT NULL,
                        agent_name TEXT NOT NULL,
                        round_num INTEGER NOT NULL,
                        turn_num INTEGER NOT NULL,
                        working_notes_before TEXT NOT NULL DEFAULT '',
                        working_notes_after TEXT NOT NULL DEFAULT '',
                        status_note TEXT NOT NULL DEFAULT '',
                        visible_message_count INTEGER NOT NULL DEFAULT 0,
                        document_section_count INTEGER NOT NULL DEFAULT 0,
                        context_summary_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (experiment_id) REFERENCES experiments(id) ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_messages_exp ON messages(experiment_id, id);
                    CREATE INDEX IF NOT EXISTS idx_calls_exp ON model_calls(experiment_id, id);
                    CREATE INDEX IF NOT EXISTS idx_agents_exp ON agents(experiment_id, name);
                    CREATE INDEX IF NOT EXISTS idx_doc_sections_exp ON document_sections(experiment_id, order_index, id);
                    CREATE INDEX IF NOT EXISTS idx_turn_snapshots_exp ON agent_turn_snapshots(experiment_id, agent_name, id);
                    """
                )
                # Safe additive migrations for existing databases
                cols = {r["name"] for r in conn.execute("PRAGMA table_info(experiments)").fetchall()}
                if "turn_delay_seconds" not in cols:
                    conn.execute("ALTER TABLE experiments ADD COLUMN turn_delay_seconds REAL NOT NULL DEFAULT 0.0")
                if "pause_after_round" not in cols:
                    conn.execute("ALTER TABLE experiments ADD COLUMN pause_after_round INTEGER NOT NULL DEFAULT 0")
                if "sandbox_env" not in cols:
                    conn.execute("ALTER TABLE experiments ADD COLUMN sandbox_env TEXT NOT NULL DEFAULT 'none'")
                if "sandbox_state" not in cols:
                    conn.execute("ALTER TABLE experiments ADD COLUMN sandbox_state TEXT NOT NULL DEFAULT ''")
                if "next_agent_index" not in cols:
                    conn.execute("ALTER TABLE experiments ADD COLUMN next_agent_index INTEGER NOT NULL DEFAULT 0")
                if "is_favorite" not in cols:
                    conn.execute("ALTER TABLE experiments ADD COLUMN is_favorite INTEGER NOT NULL DEFAULT 0")
                if "is_archived" not in cols:
                    conn.execute("ALTER TABLE experiments ADD COLUMN is_archived INTEGER NOT NULL DEFAULT 0")
                if "ai_report_json" not in cols:
                    conn.execute("ALTER TABLE experiments ADD COLUMN ai_report_json TEXT NOT NULL DEFAULT ''")
                agent_cols = {r["name"] for r in conn.execute("PRAGMA table_info(agents)").fetchall()}
                if "model" not in agent_cols:
                    conn.execute("ALTER TABLE agents ADD COLUMN model TEXT NOT NULL DEFAULT ''")
                conn.commit()
            finally:
                conn.close()

    def _row_to_experiment(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["cost_missing"] = bool(d.get("cost_missing", 0))
        d["pause_after_round"] = bool(d.get("pause_after_round", 0))
        d["turn_delay_seconds"] = float(d.get("turn_delay_seconds", 0.0) or 0.0)
        d["sandbox_env"] = str(d.get("sandbox_env") or "none")
        d["sandbox_state"] = str(d.get("sandbox_state") or "")
        d["next_agent_index"] = int(d.get("next_agent_index", 0) or 0)
        d["is_favorite"] = bool(d.get("is_favorite", 0))
        d["is_archived"] = bool(d.get("is_archived", 0))
        raw_ai = str(d.get("ai_report_json") or "")
        d["ai_report_json"] = raw_ai
        if raw_ai:
            try:
                parsed_ai = json.loads(raw_ai)
                d["ai_report"] = parsed_ai if isinstance(parsed_ai, dict) else None
            except Exception:
                d["ai_report"] = None
        else:
            d["ai_report"] = None
        return d

    def reconcile_interrupted_experiments(self) -> int:
        """Mark experiments left in 'running' state after restart as stopped."""
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id FROM experiments WHERE status = 'running'"
                ).fetchall()
                count = len(rows)
                if count > 0:
                    conn.execute(
                        """
                        UPDATE experiments
                        SET status = 'stopped',
                            stop_reason = 'server_restarted',
                            error_message = 'Experiment wurde durch Server-Neustart unterbrochen.',
                            active_agent = NULL,
                            ended_at = ?
                        WHERE status = 'running'
                        """,
                        (now,),
                    )
                    conn.execute(
                        """
                        UPDATE agents
                        SET status = 'stopped'
                        WHERE experiment_id IN (SELECT id FROM experiments WHERE stop_reason = 'server_restarted')
                          AND status = 'thinking'
                        """
                    )
                    for row in rows:
                        conn.execute(
                            """
                            INSERT INTO messages (experiment_id, round_num, sender, recipient, kind, content, created_at)
                            VALUES (?, 0, 'System', NULL, 'system', ?, ?)
                            """,
                            (
                                row["id"],
                                "Experiment durch Server-Neustart unterbrochen und sicher gestoppt.",
                                now,
                            ),
                        )
                    conn.commit()
                return count
            finally:
                conn.close()

    def create_experiment(
        self,
        *,
        title: str,
        prompt: str,
        mode: str,
        provider: str,
        model: str,
        agent_count: int,
        max_calls: int,
        max_duration_seconds: int,
        max_output_tokens: int,
        max_cost_usd: float,
        execution_mode: str = "sequential",
        turn_delay_seconds: float = 0.0,
        pause_after_round: bool = False,
        agent_models: Optional[list[str]] = None,
        sandbox_env: str = "none",
        sandbox_state: str = "",
    ) -> dict[str, Any]:
        exp_id = str(uuid.uuid4())
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO experiments (
                        id, title, prompt, mode, provider, model, agent_count,
                        execution_mode, status, max_calls, max_duration_seconds,
                        max_output_tokens, max_cost_usd, turn_delay_seconds,
                        pause_after_round, sandbox_env, sandbox_state, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'idle', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        exp_id,
                        title.strip(),
                        prompt.strip(),
                        mode,
                        provider,
                        model.strip(),
                        agent_count,
                        execution_mode,
                        max_calls,
                        max_duration_seconds,
                        max_output_tokens,
                        float(max_cost_usd),
                        float(max(0.0, min(30.0, turn_delay_seconds))),
                        int(bool(pause_after_round)),
                        (sandbox_env or "none").strip() or "none",
                        sandbox_state or "",
                        now,
                    ),
                )
                for idx in range(agent_count):
                    agent_name = f"Agent-{idx + 1}"
                    color = AGENT_COLORS[idx % len(AGENT_COLORS)]
                    assigned_model = (
                        agent_models[idx].strip()
                        if agent_models and idx < len(agent_models) and agent_models[idx].strip()
                        else model.strip()
                    )
                    conn.execute(
                        """
                        INSERT INTO agents (id, experiment_id, name, color, model, status, status_note, working_notes)
                        VALUES (?, ?, ?, ?, ?, 'waiting', 'Bereit', '')
                        """,
                        (str(uuid.uuid4()), exp_id, agent_name, color, assigned_model),
                    )
                conn.commit()
            finally:
                conn.close()
        return self.get_experiment_full(exp_id)  # type: ignore[return-value]

    def list_experiments(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT * FROM experiments
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                return [self._row_to_experiment(r) for r in rows]
            finally:
                conn.close()

    def get_experiment(self, exp_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM experiments WHERE id = ?",
                    (exp_id,),
                ).fetchone()
                return self._row_to_experiment(row) if row else None
            finally:
                conn.close()

    def get_agents(self, exp_id: str) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT * FROM agents
                    WHERE experiment_id = ?
                    ORDER BY name ASC
                    """,
                    (exp_id,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_messages(self, exp_id: str) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT * FROM messages
                    WHERE experiment_id = ?
                    ORDER BY id ASC
                    """,
                    (exp_id,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_model_calls(self, exp_id: str) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT * FROM model_calls
                    WHERE experiment_id = ?
                    ORDER BY id ASC
                    """,
                    (exp_id,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_document_sections(self, exp_id: str) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT * FROM document_sections
                    WHERE experiment_id = ?
                    ORDER BY order_index ASC, id ASC
                    """,
                    (exp_id,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def upsert_document_section(
        self,
        *,
        experiment_id: str,
        section_key: str,
        title: str,
        content: str,
        author: str,
        order_index: Optional[int] = None,
        mode: str = "replace",
        find: str = "",
        replace_with: str = "",
    ) -> dict[str, Any]:
        import re as _re

        norm_key = _re.sub(r"[^a-z0-9_-]+", "-", (section_key or "").strip().lower()).strip("-_")[:80]
        if not norm_key:
            norm_key = "abschnitt"
        clean_title = _re.sub(r"\s*\(v\d+[^)]*\)\s*$", "", (title or "").strip(), flags=_re.IGNORECASE).strip()[:160]
        clean_content = (content or "").strip()[:16000]
        has_explicit_order = isinstance(order_index, (int, float)) and not isinstance(order_index, bool)
        explicit_order = max(0, min(9999, int(order_index))) if has_explicit_order else None
        write_mode = mode if mode in {"replace", "append", "patch"} else "replace"
        now = utc_now_iso()

        def _leading_section_num(t: str, k: str) -> Optional[int]:
            m = _re.match(r"^\s*(\d{1,3})\s*[.\-:)]", t) or _re.match(r"^(\d{1,3})[-_]", k)
            if m:
                return int(m.group(1))
            return None

        def _infer_order_index(t: str, k: str) -> int:
            num = _leading_section_num(t, k)
            if num is not None:
                return max(0, min(9999, num * 10))
            return 100

        def _normalize_order_scale(conn_obj: sqlite3.Connection, candidate: int, t: str, k: str) -> int:
            # Fix scale mismatch when an agent sends e.g. order_index=4 alongside 10/20/30
            num = _leading_section_num(t, k)
            if num is not None and 1 <= num <= 9 and candidate == num:
                other_rows = conn_obj.execute(
                    "SELECT order_index FROM document_sections WHERE experiment_id = ? AND section_key != ?",
                    (experiment_id, norm_key),
                ).fetchall()
                if other_rows and all(
                    int(r["order_index"]) >= 10 and int(r["order_index"]) % 10 == 0 for r in other_rows
                ):
                    return num * 10
            return candidate

        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT * FROM document_sections WHERE experiment_id = ? AND section_key = ?",
                    (experiment_id, norm_key),
                ).fetchone()
                if existing:
                    ex = dict(existing)
                    new_title = clean_title or ex["title"]
                    if write_mode in {"patch", "append"}:
                        new_order = int(ex["order_index"])
                    else:
                        new_order = (
                            _normalize_order_scale(conn, explicit_order, new_title, norm_key)
                            if explicit_order is not None
                            else int(ex["order_index"])
                        )
                    ex_content = ex["content"]
                    if write_mode == "patch":
                        if find:
                            if find in ex_content:
                                new_content = ex_content.replace(find, replace_with, 1)[:24000]
                            else:
                                # Never silently append full text when patch target is missing
                                result = dict(ex)
                                result["patch_not_found"] = True
                                return result
                        elif clean_content:
                            ex_stripped = ex_content.strip()
                            if clean_content in ex_stripped:
                                result = dict(ex)
                                result["patch_not_found"] = False
                                result["unchanged"] = True
                                return result
                            prefix_len = min(60, len(ex_stripped), len(clean_content))
                            looks_like_full_rewrite = (
                                (prefix_len >= 25 and clean_content[:prefix_len] == ex_stripped[:prefix_len])
                                or (len(ex_stripped) > 0 and len(clean_content) >= int(len(ex_stripped) * 0.6))
                            )
                            if looks_like_full_rewrite:
                                new_content = clean_content[:24000]
                            else:
                                new_content = f"{ex_content.rstrip()}\n\n{clean_content}"[:24000]
                        else:
                            result = dict(ex)
                            result["patch_not_found"] = True
                            return result
                    elif write_mode == "append":
                        ex_stripped = ex_content.strip()
                        if not clean_content or clean_content in ex_stripped:
                            result = dict(ex)
                            result["patch_not_found"] = False
                            result["unchanged"] = True
                            return result
                        prefix_len = min(80, len(ex_stripped), len(clean_content))
                        if prefix_len >= 30 and clean_content[:prefix_len] == ex_stripped[:prefix_len]:
                            new_content = clean_content[:24000]
                        else:
                            new_content = f"{ex_content.rstrip()}\n\n{clean_content}"[:24000]
                    else:
                        new_content = clean_content[:24000]
                    new_version = int(ex["version"]) + 1
                    conn.execute(
                        """
                        UPDATE document_sections
                        SET title = ?, order_index = ?, content = ?, author = ?, version = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (new_title, new_order, new_content, author, new_version, now, ex["id"]),
                    )
                    row = conn.execute("SELECT * FROM document_sections WHERE id = ?", (ex["id"],)).fetchone()
                    conn.commit()
                    out = dict(row)
                    out["patch_not_found"] = False
                    return out
                else:
                    initial_content = clean_content if clean_content else (replace_with or "").strip()[:16000]
                    new_title = clean_title or norm_key.replace("-", " ").title()
                    raw_new_order = (
                        explicit_order if explicit_order is not None else _infer_order_index(new_title, norm_key)
                    )
                    new_order = _normalize_order_scale(conn, raw_new_order, new_title, norm_key)
                    cur = conn.execute(
                        """
                        INSERT INTO document_sections (
                            experiment_id, section_key, title, order_index, content, author, version, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                        """,
                        (experiment_id, norm_key, new_title, new_order, initial_content, author, now),
                    )
                    row = conn.execute("SELECT * FROM document_sections WHERE id = ?", (cur.lastrowid,)).fetchone()
                    conn.commit()
                    return dict(row)
            finally:
                conn.close()

    def delete_document_section(self, experiment_id: str, section_key: str) -> Optional[dict[str, Any]]:
        import re as _re

        norm_key = _re.sub(r"[^a-z0-9_-]+", "-", (section_key or "").strip().lower()).strip("-_")[:80]
        if not norm_key:
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM document_sections WHERE experiment_id = ? AND section_key = ?",
                    (experiment_id, norm_key),
                ).fetchone()
                if not row:
                    return None
                conn.execute("DELETE FROM document_sections WHERE id = ?", (row["id"],))
                conn.commit()
                return dict(row)
            finally:
                conn.close()

    def get_experiment_full(self, exp_id: str) -> Optional[dict[str, Any]]:
        exp = self.get_experiment(exp_id)
        if not exp:
            return None
        return {
            "experiment": exp,
            "agents": self.get_agents(exp_id),
            "messages": self.get_messages(exp_id),
            "model_calls": self.get_model_calls(exp_id),
            "document_sections": self.get_document_sections(exp_id),
            "memory_snapshots": self.get_turn_snapshots(exp_id, include_context=False),
        }

    def update_experiment(self, exp_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        if not fields:
            return self.get_experiment(exp_id)
        allowed = {
            "title",
            "status",
            "stop_reason",
            "error_message",
            "max_calls",
            "max_duration_seconds",
            "calls_made",
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "total_cost_usd",
            "cost_missing",
            "current_round",
            "next_agent_index",
            "is_favorite",
            "is_archived",
            "active_agent",
            "started_at",
            "ended_at",
            "sandbox_state",
            "ai_report_json",
        }
        bool_fields = {"cost_missing", "is_favorite", "is_archived"}
        filtered: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k in bool_fields:
                filtered[k] = int(bool(v))
            elif k == "title":
                filtered[k] = str(v).strip()
            else:
                filtered[k] = v
        if not filtered:
            return self.get_experiment(exp_id)
        assignments = ", ".join(f"{k} = ?" for k in filtered)
        values = list(filtered.values()) + [exp_id]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    f"UPDATE experiments SET {assignments} WHERE id = ?",
                    values,
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_experiment(exp_id)

    def update_agent(self, exp_id: str, agent_name: str, **fields: Any) -> Optional[dict[str, Any]]:
        if not fields:
            return None
        allowed = {
            "status",
            "status_note",
            "working_notes",
            "turns_completed",
            "prompt_tokens",
            "completion_tokens",
            "total_cost_usd",
            "last_active_at",
        }
        filtered = {k: v for k, v in fields.items() if k in allowed}
        if not filtered:
            return None
        assignments = ", ".join(f"{k} = ?" for k in filtered)
        values = list(filtered.values()) + [exp_id, agent_name]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    f"UPDATE agents SET {assignments} WHERE experiment_id = ? AND name = ?",
                    values,
                )
                row = conn.execute(
                    "SELECT * FROM agents WHERE experiment_id = ? AND name = ?",
                    (exp_id, agent_name),
                ).fetchone()
                conn.commit()
                return dict(row) if row else None
            finally:
                conn.close()

    def set_all_agents_status(self, exp_id: str, status: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE agents SET status = ? WHERE experiment_id = ?",
                    (status, exp_id),
                )
                conn.commit()
            finally:
                conn.close()

    def add_message(
        self,
        *,
        experiment_id: str,
        round_num: int,
        sender: str,
        recipient: Optional[str],
        kind: str,
        content: str,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO messages (experiment_id, round_num, sender, recipient, kind, content, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (experiment_id, round_num, sender, recipient, kind, content, now),
                )
                msg_id = cur.lastrowid
                row = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
                conn.commit()
                return dict(row)
            finally:
                conn.close()

    def log_model_call(
        self,
        *,
        experiment_id: str,
        agent_name: str,
        round_num: int,
        provider: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        reported_cost_usd: Optional[float],
        latency_ms: int,
        status: str,
        error_message: Optional[str] = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO model_calls (
                        experiment_id, agent_name, round_num, provider, model,
                        prompt_tokens, completion_tokens, total_tokens,
                        reported_cost_usd, latency_ms, status, error_message, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        experiment_id,
                        agent_name,
                        round_num,
                        provider,
                        model,
                        prompt_tokens,
                        completion_tokens,
                        total_tokens,
                        reported_cost_usd,
                        latency_ms,
                        status,
                        error_message,
                        now,
                    ),
                )
                call_id = cur.lastrowid
                row = conn.execute("SELECT * FROM model_calls WHERE id = ?", (call_id,)).fetchone()
                conn.commit()
                return dict(row)
            finally:
                conn.close()

    def _row_to_snapshot(self, row: sqlite3.Row, include_context: bool = False) -> dict[str, Any]:
        raw = dict(row)
        before = str(raw.get("working_notes_before") or "")
        after = str(raw.get("working_notes_after") or "")
        ctx_raw = raw.pop("context_summary_json", "{}")
        raw["diff"] = compute_notes_diff(before, after)
        if include_context:
            try:
                parsed = json.loads(ctx_raw or "{}")
                raw["context_summary"] = parsed if isinstance(parsed, dict) else {}
            except Exception:
                raw["context_summary"] = {}
        return raw

    def add_turn_snapshot(
        self,
        *,
        experiment_id: str,
        agent_name: str,
        round_num: int,
        turn_num: int,
        working_notes_before: str,
        working_notes_after: str,
        status_note: str,
        visible_message_count: int,
        document_section_count: int,
        context_summary: dict[str, Any],
    ) -> dict[str, Any]:
        now = utc_now_iso()
        ctx_json = json.dumps(context_summary or {}, ensure_ascii=False)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO agent_turn_snapshots (
                        experiment_id, agent_name, round_num, turn_num,
                        working_notes_before, working_notes_after, status_note,
                        visible_message_count, document_section_count,
                        context_summary_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        experiment_id,
                        agent_name,
                        int(round_num),
                        int(turn_num),
                        (working_notes_before or "")[:8000],
                        (working_notes_after or "")[:8000],
                        (status_note or "")[:200],
                        int(visible_message_count),
                        int(document_section_count),
                        ctx_json,
                        now,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM agent_turn_snapshots WHERE id = ?",
                    (cur.lastrowid,),
                ).fetchone()
                conn.commit()
                return self._row_to_snapshot(row, include_context=False)
            finally:
                conn.close()

    def get_turn_snapshots(
        self,
        exp_id: str,
        agent_name: Optional[str] = None,
        include_context: bool = False,
    ) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if agent_name:
                    rows = conn.execute(
                        """
                        SELECT * FROM agent_turn_snapshots
                        WHERE experiment_id = ? AND agent_name = ?
                        ORDER BY id ASC
                        """,
                        (exp_id, agent_name),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT * FROM agent_turn_snapshots
                        WHERE experiment_id = ?
                        ORDER BY id ASC
                        """,
                        (exp_id,),
                    ).fetchall()
                return [self._row_to_snapshot(r, include_context=include_context) for r in rows]
            finally:
                conn.close()

    def get_turn_snapshot(self, exp_id: str, snapshot_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT * FROM agent_turn_snapshots
                    WHERE experiment_id = ? AND id = ?
                    """,
                    (exp_id, int(snapshot_id)),
                ).fetchone()
                return self._row_to_snapshot(row, include_context=True) if row else None
            finally:
                conn.close()

    def get_live_spend_summary(self) -> tuple[int, float]:
        """Return (count_of_live_experiments, sum_total_cost_usd)."""
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(total_cost_usd), 0.0) FROM experiments WHERE mode = 'live'"
                ).fetchone()
                return int(row[0] or 0), float(row[1] or 0.0)
            finally:
                conn.close()

    def delete_experiment(self, exp_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM experiments WHERE id = ?", (exp_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()
