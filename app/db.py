from __future__ import annotations

import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from app.config import AGENT_COLORS


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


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

                    CREATE INDEX IF NOT EXISTS idx_messages_exp ON messages(experiment_id, id);
                    CREATE INDEX IF NOT EXISTS idx_calls_exp ON model_calls(experiment_id, id);
                    CREATE INDEX IF NOT EXISTS idx_agents_exp ON agents(experiment_id, name);
                    CREATE INDEX IF NOT EXISTS idx_doc_sections_exp ON document_sections(experiment_id, order_index, id);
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
        }

    def update_experiment(self, exp_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        if not fields:
            return self.get_experiment(exp_id)
        allowed = {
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
            "active_agent",
            "started_at",
            "ended_at",
            "sandbox_state",
        }
        filtered = {k: (int(v) if k == "cost_missing" else v) for k, v in fields.items() if k in allowed}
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
