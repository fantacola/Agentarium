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
                        mode TEXT NOT NULL CHECK(mode IN ('demo', 'live', 'local')),
                        provider TEXT NOT NULL CHECK(provider IN ('demo', 'openrouter', 'local')),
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
                if "neutral_prompt" not in cols:
                    conn.execute("ALTER TABLE experiments ADD COLUMN neutral_prompt INTEGER NOT NULL DEFAULT 0")
                msg_cols = {r["name"] for r in conn.execute("PRAGMA table_info(messages)").fetchall()}
                if "event_type" not in msg_cols:
                    conn.execute("ALTER TABLE messages ADD COLUMN event_type TEXT NOT NULL DEFAULT ''")
                # Migrate legacy experiments CHECK constraints to allow mode/provider='local'
                ddl_row = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type='table' AND name='experiments'"
                ).fetchone()
                if ddl_row and "'local'" not in str(ddl_row["sql"] or ""):
                    all_cols = [r["name"] for r in conn.execute("PRAGMA table_info(experiments)").fetchall()]
                    col_list_sql = ", ".join(all_cols)
                    conn.commit()
                    conn.execute("PRAGMA foreign_keys = OFF")
                    try:
                        conn.execute(
                            """
                            CREATE TABLE experiments_new (
                                id TEXT PRIMARY KEY,
                                title TEXT NOT NULL,
                                prompt TEXT NOT NULL,
                                mode TEXT NOT NULL CHECK(mode IN ('demo', 'live', 'local')),
                                provider TEXT NOT NULL CHECK(provider IN ('demo', 'openrouter', 'local')),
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
                                ended_at TEXT,
                                turn_delay_seconds REAL NOT NULL DEFAULT 0.0,
                                pause_after_round INTEGER NOT NULL DEFAULT 0,
                                sandbox_env TEXT NOT NULL DEFAULT 'none',
                                sandbox_state TEXT NOT NULL DEFAULT '',
                                next_agent_index INTEGER NOT NULL DEFAULT 0,
                                is_favorite INTEGER NOT NULL DEFAULT 0,
                                is_archived INTEGER NOT NULL DEFAULT 0,
                                ai_report_json TEXT NOT NULL DEFAULT '',
                                neutral_prompt INTEGER NOT NULL DEFAULT 0
                            )
                            """
                        )
                        conn.execute(
                            f"INSERT INTO experiments_new ({col_list_sql}) SELECT {col_list_sql} FROM experiments"
                        )
                        conn.execute("DROP TABLE experiments")
                        conn.execute("ALTER TABLE experiments_new RENAME TO experiments")
                        conn.commit()
                    finally:
                        conn.execute("PRAGMA foreign_keys = ON")
                exp_cols_post = {r["name"] for r in conn.execute("PRAGMA table_info(experiments)").fetchall()}
                if "token_budget_enabled" not in exp_cols_post:
                    conn.execute("ALTER TABLE experiments ADD COLUMN token_budget_enabled INTEGER NOT NULL DEFAULT 0")
                if "initial_token_budget" not in exp_cols_post:
                    conn.execute("ALTER TABLE experiments ADD COLUMN initial_token_budget INTEGER NOT NULL DEFAULT 2400")
                if "token_upkeep_per_round" not in exp_cols_post:
                    conn.execute("ALTER TABLE experiments ADD COLUMN token_upkeep_per_round INTEGER NOT NULL DEFAULT 350")
                if "parent_run_id" not in exp_cols_post:
                    conn.execute("ALTER TABLE experiments ADD COLUMN parent_run_id TEXT DEFAULT NULL")
                if "forked_from_round" not in exp_cols_post:
                    conn.execute("ALTER TABLE experiments ADD COLUMN forked_from_round INTEGER DEFAULT NULL")
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS document_revisions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        experiment_id TEXT NOT NULL,
                        round_num INTEGER NOT NULL DEFAULT 0,
                        section_key TEXT NOT NULL,
                        title TEXT NOT NULL,
                        order_index INTEGER NOT NULL DEFAULT 100,
                        content TEXT NOT NULL DEFAULT '',
                        author TEXT NOT NULL DEFAULT '',
                        version INTEGER NOT NULL DEFAULT 1,
                        action TEXT NOT NULL DEFAULT 'upsert',
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (experiment_id) REFERENCES experiments(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_doc_revisions_exp_round
                        ON document_revisions(experiment_id, round_num, id);
                    """
                )
                agent_cols = {r["name"] for r in conn.execute("PRAGMA table_info(agents)").fetchall()}
                if "model" not in agent_cols:
                    conn.execute("ALTER TABLE agents ADD COLUMN model TEXT NOT NULL DEFAULT ''")
                if "token_balance" not in agent_cols:
                    conn.execute("ALTER TABLE agents ADD COLUMN token_balance INTEGER DEFAULT NULL")
                if "initial_token_budget" not in agent_cols:
                    conn.execute("ALTER TABLE agents ADD COLUMN initial_token_budget INTEGER DEFAULT NULL")
                if "tokens_sent" not in agent_cols:
                    conn.execute("ALTER TABLE agents ADD COLUMN tokens_sent INTEGER NOT NULL DEFAULT 0")
                if "tokens_received" not in agent_cols:
                    conn.execute("ALTER TABLE agents ADD COLUMN tokens_received INTEGER NOT NULL DEFAULT 0")
                if "eliminated_round" not in agent_cols:
                    conn.execute("ALTER TABLE agents ADD COLUMN eliminated_round INTEGER DEFAULT NULL")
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
        d["neutral_prompt"] = bool(d.get("neutral_prompt", 0))
        d["token_budget_enabled"] = bool(d.get("token_budget_enabled", 0))
        d["initial_token_budget"] = int(d.get("initial_token_budget", 2400) or 2400)
        d["token_upkeep_per_round"] = int(
            d.get("token_upkeep_per_round", 350) if d.get("token_upkeep_per_round") is not None else 350
        )
        d["parent_run_id"] = str(d["parent_run_id"]) if d.get("parent_run_id") else None
        d["forked_from_round"] = (
            int(d["forked_from_round"]) if d.get("forked_from_round") is not None else None
        )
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
                            error_message = 'Experiment was interrupted by a server restart.',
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
                                "Experiment interrupted by server restart and safely stopped.",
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
        neutral_prompt: bool = False,
        token_budget_enabled: bool = False,
        initial_token_budget: int = 2400,
        token_upkeep_per_round: int = 350,
        initial_agent_token_budgets: Optional[list[int]] = None,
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
                        pause_after_round, sandbox_env, sandbox_state, neutral_prompt,
                        token_budget_enabled, initial_token_budget, token_upkeep_per_round, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'idle', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        int(bool(neutral_prompt)),
                        int(bool(token_budget_enabled)),
                        int(initial_token_budget),
                        int(token_upkeep_per_round),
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
                    if token_budget_enabled:
                        start_bal = (
                            int(initial_agent_token_budgets[idx])
                            if initial_agent_token_budgets and idx < len(initial_agent_token_budgets)
                            else int(initial_token_budget)
                        )
                        init_bal: Optional[int] = start_bal
                        cur_bal: Optional[int] = start_bal
                    else:
                        init_bal = None
                        cur_bal = None
                    conn.execute(
                        """
                        INSERT INTO agents (
                            id, experiment_id, name, color, model, status, status_note, working_notes,
                            token_balance, initial_token_budget
                        )
                        VALUES (?, ?, ?, ?, ?, 'waiting', 'Ready', '', ?, ?)
                        """,
                        (str(uuid.uuid4()), exp_id, agent_name, color, assigned_model, cur_bal, init_bal),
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
        round_num: int = 0,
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
                    conn.execute(
                        """
                        INSERT INTO document_revisions (
                            experiment_id, round_num, section_key, title, order_index, content, author, version, action, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'upsert', ?)
                        """,
                        (experiment_id, int(round_num), norm_key, new_title, new_order, new_content, author, new_version, now),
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
                    conn.execute(
                        """
                        INSERT INTO document_revisions (
                            experiment_id, round_num, section_key, title, order_index, content, author, version, action, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 'upsert', ?)
                        """,
                        (experiment_id, int(round_num), norm_key, new_title, new_order, initial_content, author, now),
                    )
                    row = conn.execute("SELECT * FROM document_sections WHERE id = ?", (cur.lastrowid,)).fetchone()
                    conn.commit()
                    return dict(row)
            finally:
                conn.close()

    def delete_document_section(self, experiment_id: str, section_key: str, round_num: int = 0) -> Optional[dict[str, Any]]:
        import re as _re

        norm_key = _re.sub(r"[^a-z0-9_-]+", "-", (section_key or "").strip().lower()).strip("-_")[:80]
        if not norm_key:
            return None
        now = utc_now_iso()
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
                conn.execute(
                    """
                    INSERT INTO document_revisions (
                        experiment_id, round_num, section_key, title, order_index, content, author, version, action, created_at
                    ) VALUES (?, ?, ?, ?, ?, '', ?, ?, 'delete', ?)
                    """,
                    (
                        experiment_id,
                        int(round_num),
                        norm_key,
                        row["title"],
                        row["order_index"],
                        row["author"],
                        int(row["version"]) + 1,
                        now,
                    ),
                )
                conn.commit()
                return dict(row)
            finally:
                conn.close()

    def fork_experiment(
        self,
        source_exp_id: str,
        *,
        fork_round: int,
        title: Optional[str] = None,
        prompt: Optional[str] = None,
        model: Optional[str] = None,
        agent_models: Optional[list[str]] = None,
    ) -> Optional[dict[str, Any]]:
        """Create a new stopped experiment forked from source_exp_id at end of fork_round."""
        src_full = self.get_experiment_full(source_exp_id)
        if not src_full:
            return None
        src_exp = src_full["experiment"]
        src_agents = src_full.get("agents") or []
        src_messages = src_full.get("messages") or []
        src_calls = src_full.get("model_calls") or []
        src_snaps = src_full.get("memory_snapshots") or []
        src_docs = src_full.get("document_sections") or []

        max_round_available = max(
            [int(src_exp.get("current_round") or 0)]
            + [int(m.get("round_num") or 0) for m in src_messages]
            + [int(c.get("round_num") or 0) for c in src_calls]
        )
        r_fork = int(fork_round)
        if r_fork < 0 or r_fork > max_round_available:
            raise ValueError(f"Fork round must be between 0 and {max_round_available}.")

        f_messages = [m for m in src_messages if int(m.get("round_num") or 0) <= r_fork]
        f_calls = [
            c
            for c in src_calls
            if int(c.get("round_num") or 0) <= r_fork and str(c.get("agent_name") or "") != "Evaluator"
        ]
        f_snaps_ids = {int(s["id"]) for s in src_snaps if int(s.get("round_num") or 0) <= r_fork}

        calls_made = len(f_calls)
        prompt_tokens = sum(int(c.get("prompt_tokens") or 0) for c in f_calls)
        completion_tokens = sum(int(c.get("completion_tokens") or 0) for c in f_calls)
        total_tokens = sum(int(c.get("total_tokens") or 0) for c in f_calls)
        total_cost = round(sum(float(c.get("reported_cost_usd") or 0.0) for c in f_calls), 8)

        new_title = (title or "").strip()[:200] or f"{src_exp['title']} (Fork R{r_fork})"
        new_prompt = (prompt or "").strip()[:6000] or src_exp["prompt"]
        token_budget_enabled = bool(src_exp.get("token_budget_enabled", False))
        upkeep = int(src_exp.get("token_upkeep_per_round") or 0)

        # Resolve per-agent models
        resolved_models: list[str] = []
        for idx, a in enumerate(src_agents):
            if agent_models and idx < len(agent_models) and str(agent_models[idx] or "").strip():
                resolved_models.append(str(agent_models[idx]).strip()[:150])
            elif model and str(model).strip():
                resolved_models.append(str(model).strip()[:150])
            else:
                resolved_models.append(str(a.get("model") or src_exp.get("model") or "").strip()[:150])
        unique_models = list(dict.fromkeys(m for m in resolved_models if m))
        display_model = (
            unique_models[0]
            if len(unique_models) == 1
            else (f"Mix ({len(unique_models)} models)" if len(unique_models) > 1 else str(src_exp.get("model") or ""))
        )

        # Reconstruct per-agent token balances, transfers, elimination, working notes, usage
        agent_names = {a["name"] for a in src_agents}
        bal_map: dict[str, Optional[int]] = {}
        init_map: dict[str, Optional[int]] = {}
        sent_map: dict[str, int] = {a["name"]: 0 for a in src_agents}
        recv_map: dict[str, int] = {a["name"]: 0 for a in src_agents}
        elim_round_map: dict[str, Optional[int]] = {a["name"]: None for a in src_agents}

        for a in src_agents:
            if token_budget_enabled:
                ib = int(
                    a["initial_token_budget"]
                    if a.get("initial_token_budget") is not None
                    else (src_exp.get("initial_token_budget") or 2400)
                )
                init_map[a["name"]] = ib
                bal_map[a["name"]] = ib
            else:
                init_map[a["name"]] = None
                bal_map[a["name"]] = None

        if token_budget_enabled and r_fork > 0:
            for r in range(1, r_fork + 1):
                for c in f_calls:
                    if int(c.get("round_num") or 0) != r:
                        continue
                    an = str(c.get("agent_name") or "")
                    if an in bal_map and bal_map[an] is not None:
                        spend = max(upkeep, int(c.get("completion_tokens") or 0))
                        bal_map[an] = max(0, int(bal_map[an]) - spend)  # type: ignore[arg-type]
                for m in f_messages:
                    if int(m.get("round_num") or 0) != r:
                        continue
                    if str(m.get("event_type") or "") == "token_transfer":
                        s_name = str(m.get("sender") or "")
                        r_name = str(m.get("recipient") or "")
                        m_amt = re.search(r"transferred\s+(\d+)\s+tokens", str(m.get("content") or ""))
                        amt = int(m_amt.group(1)) if m_amt else 0
                        if amt > 0 and s_name in agent_names and r_name in agent_names:
                            if bal_map[s_name] is not None:
                                bal_map[s_name] = max(0, int(bal_map[s_name]) - amt)  # type: ignore[arg-type]
                            if bal_map[r_name] is not None:
                                bal_map[r_name] = int(bal_map[r_name]) + amt  # type: ignore[arg-type]
                            sent_map[s_name] += amt
                            recv_map[r_name] += amt
                for a in src_agents:
                    an = a["name"]
                    if elim_round_map[an] is None and bal_map[an] == 0:
                        elim_round_map[an] = r

        now = utc_now_iso()
        new_exp_id = str(uuid.uuid4())
        with self._lock:
            conn = self._connect()
            try:
                src_raw_snaps = conn.execute(
                    "SELECT * FROM agent_turn_snapshots WHERE experiment_id = ? AND round_num <= ? ORDER BY id ASC",
                    (source_exp_id, r_fork),
                ).fetchall()
                src_revs = conn.execute(
                    "SELECT * FROM document_revisions WHERE experiment_id = ? AND round_num <= ? ORDER BY id ASC",
                    (source_exp_id, r_fork),
                ).fetchall()
                any_src_revs = conn.execute(
                    "SELECT 1 FROM document_revisions WHERE experiment_id = ? LIMIT 1",
                    (source_exp_id,),
                ).fetchone()

                latest_snap_by_agent: dict[str, sqlite3.Row] = {}
                for sr in src_raw_snaps:
                    latest_snap_by_agent[str(sr["agent_name"])] = sr

                conn.execute(
                    """
                    INSERT INTO experiments (
                        id, title, prompt, mode, provider, model, agent_count,
                        execution_mode, status, stop_reason, error_message,
                        max_calls, max_duration_seconds, max_output_tokens, max_cost_usd,
                        calls_made, prompt_tokens, completion_tokens, total_tokens,
                        total_cost_usd, cost_missing, current_round, active_agent,
                        turn_delay_seconds, pause_after_round, sandbox_env, sandbox_state,
                        next_agent_index, is_favorite, is_archived, ai_report_json, neutral_prompt,
                        token_budget_enabled, initial_token_budget, token_upkeep_per_round,
                        parent_run_id, forked_from_round, created_at, started_at, ended_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'stopped', NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, NULL, ?, ?, ?, ?, 0, 0, 0, '', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_exp_id,
                        new_title,
                        new_prompt,
                        src_exp["mode"],
                        src_exp["provider"],
                        display_model,
                        len(src_agents),
                        src_exp.get("execution_mode", "sequential"),
                        max(int(src_exp.get("max_calls") or 0), calls_made),
                        int(src_exp.get("max_duration_seconds") or 480),
                        int(src_exp.get("max_output_tokens") or 1200),
                        float(src_exp.get("max_cost_usd") or 2.0),
                        calls_made,
                        prompt_tokens,
                        completion_tokens,
                        total_tokens,
                        total_cost,
                        r_fork,
                        float(src_exp.get("turn_delay_seconds") or 0.0),
                        int(bool(src_exp.get("pause_after_round", False))),
                        str(src_exp.get("sandbox_env") or "none"),
                        str(src_exp.get("sandbox_state") or ""),
                        int(bool(src_exp.get("neutral_prompt", False))),
                        int(token_budget_enabled),
                        int(src_exp.get("initial_token_budget") or 2400),
                        upkeep,
                        source_exp_id,
                        r_fork,
                        now,
                        src_exp.get("started_at") or now,
                        now,
                    ),
                )

                for idx, a in enumerate(src_agents):
                    an = a["name"]
                    ag_calls = [c for c in f_calls if str(c.get("agent_name") or "") == an]
                    ls = latest_snap_by_agent.get(an)
                    notes = str(ls["working_notes_after"]) if ls is not None else ""
                    snote = str(ls["status_note"]) if ls is not None else "Ready"
                    er = elim_round_map[an]
                    status = "eliminated" if er is not None else "waiting"
                    if er is not None:
                        snote = f"Eliminated in Round {er} (0 tokens)"
                    conn.execute(
                        """
                        INSERT INTO agents (
                            id, experiment_id, name, color, model, status, status_note, working_notes,
                            turns_completed, prompt_tokens, completion_tokens, total_cost_usd, last_active_at,
                            token_balance, initial_token_budget, tokens_sent, tokens_received, eliminated_round
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            new_exp_id,
                            an,
                            a.get("color", "#8B83FF"),
                            resolved_models[idx],
                            status,
                            snote,
                            notes,
                            len(ag_calls),
                            sum(int(c.get("prompt_tokens") or 0) for c in ag_calls),
                            sum(int(c.get("completion_tokens") or 0) for c in ag_calls),
                            round(sum(float(c.get("reported_cost_usd") or 0.0) for c in ag_calls), 8),
                            ag_calls[-1].get("created_at") if ag_calls else None,
                            bal_map[an],
                            init_map[an],
                            sent_map[an],
                            recv_map[an],
                            er,
                        ),
                    )

                for m in f_messages:
                    conn.execute(
                        """
                        INSERT INTO messages (experiment_id, round_num, sender, recipient, kind, content, event_type, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_exp_id,
                            int(m.get("round_num") or 0),
                            str(m.get("sender") or "System"),
                            m.get("recipient"),
                            str(m.get("kind") or "system"),
                            str(m.get("content") or ""),
                            str(m.get("event_type") or ""),
                            str(m.get("created_at") or now),
                        ),
                    )

                conn.execute(
                    """
                    INSERT INTO messages (experiment_id, round_num, sender, recipient, kind, content, event_type, created_at)
                    VALUES (?, ?, 'System', NULL, 'system', ?, 'fork_origin', ?)
                    """,
                    (
                        new_exp_id,
                        r_fork,
                        f'Forked from "{src_exp["title"]}" at Round {r_fork}.',
                        now,
                    ),
                )

                for c in f_calls:
                    conn.execute(
                        """
                        INSERT INTO model_calls (
                            experiment_id, agent_name, round_num, provider, model,
                            prompt_tokens, completion_tokens, total_tokens,
                            reported_cost_usd, latency_ms, status, error_message, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_exp_id,
                            str(c.get("agent_name") or ""),
                            int(c.get("round_num") or 0),
                            str(c.get("provider") or src_exp["provider"]),
                            str(c.get("model") or display_model),
                            int(c.get("prompt_tokens") or 0),
                            int(c.get("completion_tokens") or 0),
                            int(c.get("total_tokens") or 0),
                            c.get("reported_cost_usd"),
                            int(c.get("latency_ms") or 0),
                            str(c.get("status") or "ok"),
                            c.get("error_message"),
                            str(c.get("created_at") or now),
                        ),
                    )

                for sr in src_raw_snaps:
                    if int(sr["id"]) not in f_snaps_ids:
                        continue
                    conn.execute(
                        """
                        INSERT INTO agent_turn_snapshots (
                            experiment_id, agent_name, round_num, turn_num,
                            working_notes_before, working_notes_after, status_note,
                            visible_message_count, document_section_count,
                            context_summary_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_exp_id,
                            sr["agent_name"],
                            int(sr["round_num"]),
                            int(sr["turn_num"]),
                            sr["working_notes_before"],
                            sr["working_notes_after"],
                            sr["status_note"],
                            int(sr["visible_message_count"]),
                            int(sr["document_section_count"]),
                            sr["context_summary_json"],
                            sr["created_at"],
                        ),
                    )

                if any_src_revs:
                    replayed: dict[str, dict[str, Any]] = {}
                    for rev in src_revs:
                        conn.execute(
                            """
                            INSERT INTO document_revisions (
                                experiment_id, round_num, section_key, title, order_index,
                                content, author, version, action, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_exp_id,
                                int(rev["round_num"]),
                                rev["section_key"],
                                rev["title"],
                                int(rev["order_index"]),
                                rev["content"],
                                rev["author"],
                                int(rev["version"]),
                                rev["action"],
                                rev["created_at"],
                            ),
                        )
                        if rev["action"] == "delete":
                            replayed.pop(rev["section_key"], None)
                        else:
                            replayed[rev["section_key"]] = dict(rev)
                    for sec in replayed.values():
                        conn.execute(
                            """
                            INSERT INTO document_sections (
                                experiment_id, section_key, title, order_index, content, author, version, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_exp_id,
                                sec["section_key"],
                                sec["title"],
                                int(sec["order_index"]),
                                sec["content"],
                                sec["author"],
                                int(sec["version"]),
                                sec["created_at"],
                            ),
                        )
                elif r_fork > 0:
                    # Legacy run without revision history: preserve current document sections
                    for sec in src_docs:
                        conn.execute(
                            """
                            INSERT INTO document_sections (
                                experiment_id, section_key, title, order_index, content, author, version, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_exp_id,
                                sec["section_key"],
                                sec["title"],
                                int(sec.get("order_index") or 100),
                                sec.get("content", ""),
                                sec.get("author", ""),
                                int(sec.get("version") or 1),
                                sec.get("updated_at") or now,
                            ),
                        )

                conn.commit()
            finally:
                conn.close()
        return self.get_experiment_full(new_exp_id)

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
            "token_balance",
            "initial_token_budget",
            "tokens_sent",
            "tokens_received",
            "eliminated_round",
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
                    "UPDATE agents SET status = ? WHERE experiment_id = ? AND status != 'eliminated'",
                    (status, exp_id),
                )
                conn.commit()
            finally:
                conn.close()

    def transfer_agent_tokens(
        self,
        exp_id: str,
        sender_name: str,
        recipient_name: str,
        amount: int,
    ) -> tuple[bool, str, Optional[dict[str, Any]], Optional[dict[str, Any]]]:
        """Atomically transfer survival tokens between two living agents."""
        try:
            amt = int(amount)
        except (TypeError, ValueError):
            return False, "invalid amount", None, None
        if isinstance(amount, bool) or amt <= 0:
            return False, "amount must be a positive integer", None, None
        if sender_name == recipient_name:
            return False, "cannot transfer tokens to self", None, None
        with self._lock:
            conn = self._connect()
            try:
                sender = conn.execute(
                    "SELECT * FROM agents WHERE experiment_id = ? AND name = ?",
                    (exp_id, sender_name),
                ).fetchone()
                recipient = conn.execute(
                    "SELECT * FROM agents WHERE experiment_id = ? AND name = ?",
                    (exp_id, recipient_name),
                ).fetchone()
                if not sender:
                    return False, f"sender {sender_name} not found", None, None
                if not recipient:
                    return False, f"recipient {recipient_name} not found", None, None
                if sender["status"] == "eliminated":
                    return False, f"{sender_name} is eliminated", None, None
                if recipient["status"] == "eliminated":
                    return False, f"{recipient_name} is eliminated", None, None
                if sender["token_balance"] is None or recipient["token_balance"] is None:
                    return False, "token budget is not enabled for these agents", None, None
                sender_bal = int(sender["token_balance"])
                if sender_bal < amt:
                    return False, f"insufficient balance ({sender_bal} < {amt})", None, None
                conn.execute(
                    """
                    UPDATE agents
                    SET token_balance = token_balance - ?,
                        tokens_sent = tokens_sent + ?
                    WHERE experiment_id = ? AND name = ?
                    """,
                    (amt, amt, exp_id, sender_name),
                )
                conn.execute(
                    """
                    UPDATE agents
                    SET token_balance = token_balance + ?,
                        tokens_received = tokens_received + ?
                    WHERE experiment_id = ? AND name = ?
                    """,
                    (amt, amt, exp_id, recipient_name),
                )
                u_sender = conn.execute(
                    "SELECT * FROM agents WHERE experiment_id = ? AND name = ?",
                    (exp_id, sender_name),
                ).fetchone()
                u_recipient = conn.execute(
                    "SELECT * FROM agents WHERE experiment_id = ? AND name = ?",
                    (exp_id, recipient_name),
                ).fetchone()
                conn.commit()
                return True, "", dict(u_sender) if u_sender else None, dict(u_recipient) if u_recipient else None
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
        event_type: str = "",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO messages (experiment_id, round_num, sender, recipient, kind, content, event_type, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (experiment_id, round_num, sender, recipient, kind, content, (event_type or "").strip(), now),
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

    def count_experiments(self) -> int:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT COUNT(*) FROM experiments").fetchone()
                return int(row[0] or 0)
            finally:
                conn.close()

    def import_experiment_full(
        self,
        payload: dict[str, Any],
        *,
        preserve_id: bool = False,
    ) -> dict[str, Any]:
        """Import a complete experiment JSON snapshot (remapping message IDs and evidence_ids)."""
        if not isinstance(payload, dict):
            raise ValueError("Import payload must be a JSON object.")
        exp_in = payload.get("experiment")
        agents_in = payload.get("agents")
        if not isinstance(exp_in, dict):
            raise ValueError("Missing 'experiment' object in import JSON.")
        title = str(exp_in.get("title") or "").strip()[:200]
        prompt = str(exp_in.get("prompt") or "").strip()[:6000]
        if not title or len(prompt) < 5:
            raise ValueError("Imported experiment requires a non-empty title and prompt.")
        if not isinstance(agents_in, list) or not (2 <= len(agents_in) <= 8):
            raise ValueError("Imported experiment must include between 2 and 8 agents.")

        now = utc_now_iso()
        mode_in = str(exp_in.get("mode") or "demo")
        mode = mode_in if mode_in in {"demo", "live", "local"} else "demo"
        prov_in = str(exp_in.get("provider") or ("demo" if mode == "demo" else ("local" if mode == "local" else "openrouter")))
        provider = prov_in if prov_in in {"demo", "openrouter", "local"} else "demo"
        status_in = str(exp_in.get("status") or "completed")
        status = status_in if status_in in {"idle", "completed", "stopped", "error"} else "completed"
        exec_in = str(exp_in.get("execution_mode") or "sequential")
        exec_mode = exec_in if exec_in in {"sequential", "rotating", "random", "simultaneous", "manual"} else "sequential"

        candidate_id = str(exp_in.get("id") or "").strip() if preserve_id else ""
        with self._lock:
            conn = self._connect()
            try:
                exp_id = str(uuid.uuid4())
                if candidate_id and len(candidate_id) <= 80:
                    exists = conn.execute("SELECT 1 FROM experiments WHERE id = ?", (candidate_id,)).fetchone()
                    if not exists:
                        exp_id = candidate_id

                conn.execute(
                    """
                    INSERT INTO experiments (
                        id, title, prompt, mode, provider, model, agent_count,
                        execution_mode, status, stop_reason, error_message,
                        max_calls, max_duration_seconds, max_output_tokens, max_cost_usd,
                        calls_made, prompt_tokens, completion_tokens, total_tokens,
                        total_cost_usd, cost_missing, current_round, active_agent,
                        created_at, started_at, ended_at, turn_delay_seconds,
                        pause_after_round, sandbox_env, sandbox_state, next_agent_index,
                        is_favorite, is_archived, ai_report_json, neutral_prompt,
                        token_budget_enabled, initial_token_budget, token_upkeep_per_round
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?)
                    """,
                    (
                        exp_id,
                        title,
                        prompt,
                        mode,
                        provider,
                        str(exp_in.get("model") or "demo")[:150],
                        len(agents_in),
                        exec_mode,
                        status,
                        exp_in.get("stop_reason"),
                        exp_in.get("error_message"),
                        max(1, int(exp_in.get("max_calls") or 12)),
                        max(10, int(exp_in.get("max_duration_seconds") or 180)),
                        max(100, int(exp_in.get("max_output_tokens") or 2800)),
                        float(exp_in.get("max_cost_usd") or 2.0),
                        int(exp_in.get("calls_made") or 0),
                        int(exp_in.get("prompt_tokens") or 0),
                        int(exp_in.get("completion_tokens") or 0),
                        int(exp_in.get("total_tokens") or 0),
                        float(exp_in.get("total_cost_usd") or 0.0),
                        int(bool(exp_in.get("cost_missing", False))),
                        int(exp_in.get("current_round") or 0),
                        str(exp_in.get("created_at") or now),
                        exp_in.get("started_at"),
                        exp_in.get("ended_at") or now,
                        float(exp_in.get("turn_delay_seconds") or 0.0),
                        int(bool(exp_in.get("pause_after_round", False))),
                        str(exp_in.get("sandbox_env") or "none"),
                        str(exp_in.get("sandbox_state") or ""),
                        int(exp_in.get("next_agent_index") or 0),
                        int(bool(exp_in.get("is_favorite", False))),
                        int(bool(exp_in.get("is_archived", False))),
                        int(bool(exp_in.get("neutral_prompt", False))),
                        int(bool(exp_in.get("token_budget_enabled", False))),
                        int(exp_in.get("initial_token_budget") or 2400),
                        int(
                            exp_in.get("token_upkeep_per_round")
                            if exp_in.get("token_upkeep_per_round") is not None
                            else 350
                        ),
                    ),
                )

                for idx, a in enumerate(agents_in):
                    if not isinstance(a, dict):
                        continue
                    a_name = str(a.get("name") or f"Agent-{idx + 1}")[:64]
                    a_status = str(a.get("status") or "completed")
                    if a_status == "thinking":
                        a_status = "completed"
                    tb_raw = a.get("token_balance")
                    ib_raw = a.get("initial_token_budget")
                    er_raw = a.get("eliminated_round")
                    conn.execute(
                        """
                        INSERT INTO agents (
                            id, experiment_id, name, color, model, status, status_note,
                            working_notes, turns_completed, prompt_tokens, completion_tokens,
                            total_cost_usd, last_active_at,
                            token_balance, initial_token_budget, tokens_sent, tokens_received, eliminated_round
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            exp_id,
                            a_name,
                            str(a.get("color") or AGENT_COLORS[idx % len(AGENT_COLORS)]),
                            str(a.get("model") or exp_in.get("model") or "")[:150],
                            a_status,
                            str(a.get("status_note") or "")[:200],
                            str(a.get("working_notes") or "")[:8000],
                            int(a.get("turns_completed") or 0),
                            int(a.get("prompt_tokens") or 0),
                            int(a.get("completion_tokens") or 0),
                            float(a.get("total_cost_usd") or 0.0),
                            a.get("last_active_at"),
                            int(tb_raw) if tb_raw is not None else None,
                            int(ib_raw) if ib_raw is not None else None,
                            int(a.get("tokens_sent") or 0),
                            int(a.get("tokens_received") or 0),
                            int(er_raw) if er_raw is not None else None,
                        ),
                    )

                msg_id_map: dict[int, int] = {}
                for m in (payload.get("messages") or [])[:1000]:
                    if not isinstance(m, dict):
                        continue
                    kind_in = str(m.get("kind") or "board")
                    kind = kind_in if kind_in in {"board", "direct", "human", "system"} else "board"
                    cur = conn.execute(
                        """
                        INSERT INTO messages (experiment_id, round_num, sender, recipient, kind, content, event_type, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            exp_id,
                            int(m.get("round_num") or 0),
                            str(m.get("sender") or "System")[:64],
                            str(m["recipient"])[:64] if m.get("recipient") else None,
                            kind,
                            str(m.get("content") or "")[:16000],
                            str(m.get("event_type") or "")[:40],
                            str(m.get("created_at") or now),
                        ),
                    )
                    if m.get("id") is not None and cur.lastrowid is not None:
                        try:
                            msg_id_map[int(m["id"])] = int(cur.lastrowid)
                        except (TypeError, ValueError):
                            pass

                for c in (payload.get("model_calls") or [])[:500]:
                    if not isinstance(c, dict):
                        continue
                    c_status = str(c.get("status") or "ok")
                    if c_status not in {"ok", "missing_cost", "error"}:
                        c_status = "ok"
                    conn.execute(
                        """
                        INSERT INTO model_calls (
                            experiment_id, agent_name, round_num, provider, model,
                            prompt_tokens, completion_tokens, total_tokens,
                            reported_cost_usd, latency_ms, status, error_message, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            exp_id,
                            str(c.get("agent_name") or "Agent-1")[:64],
                            int(c.get("round_num") or 0),
                            str(c.get("provider") or provider)[:40],
                            str(c.get("model") or "")[:150],
                            int(c.get("prompt_tokens") or 0),
                            int(c.get("completion_tokens") or 0),
                            int(c.get("total_tokens") or 0),
                            c.get("reported_cost_usd"),
                            int(c.get("latency_ms") or 0),
                            c_status,
                            str(c["error_message"])[:400] if c.get("error_message") else None,
                            str(c.get("created_at") or now),
                        ),
                    )

                for sec in (payload.get("document_sections") or [])[:100]:
                    if not isinstance(sec, dict):
                        continue
                    sec_key = re.sub(r"[^a-z0-9_-]+", "-", str(sec.get("section_key") or "section").lower()).strip("-_")[:80] or "section"
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO document_sections (
                            experiment_id, section_key, title, order_index, content, author, version, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            exp_id,
                            sec_key,
                            str(sec.get("title") or sec_key)[:160],
                            int(sec.get("order_index") or 100),
                            str(sec.get("content") or "")[:24000],
                            str(sec.get("author") or "Agent-1")[:64],
                            max(1, int(sec.get("version") or 1)),
                            str(sec.get("updated_at") or now),
                        ),
                    )

                for snap in (payload.get("memory_snapshots") or [])[:500]:
                    if not isinstance(snap, dict):
                        continue
                    ctx_obj = snap.get("context_summary")
                    if isinstance(ctx_obj, dict):
                        ctx_copy = dict(ctx_obj)
                        if isinstance(ctx_copy.get("visible_messages"), list):
                            remapped_vis = []
                            for vm in ctx_copy["visible_messages"]:
                                if isinstance(vm, dict):
                                    vm_copy = dict(vm)
                                    if vm_copy.get("id") is not None:
                                        try:
                                            old_mid = int(vm_copy["id"])
                                            if old_mid in msg_id_map:
                                                vm_copy["id"] = msg_id_map[old_mid]
                                        except (TypeError, ValueError):
                                            pass
                                    remapped_vis.append(vm_copy)
                            ctx_copy["visible_messages"] = remapped_vis
                        ctx_json = json.dumps(ctx_copy, ensure_ascii=False)
                    else:
                        ctx_json = "{}"
                    conn.execute(
                        """
                        INSERT INTO agent_turn_snapshots (
                            experiment_id, agent_name, round_num, turn_num,
                            working_notes_before, working_notes_after, status_note,
                            visible_message_count, document_section_count,
                            context_summary_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            exp_id,
                            str(snap.get("agent_name") or "Agent-1")[:64],
                            int(snap.get("round_num") or 1),
                            int(snap.get("turn_num") or 1),
                            str(snap.get("working_notes_before") or "")[:8000],
                            str(snap.get("working_notes_after") or "")[:8000],
                            str(snap.get("status_note") or "")[:200],
                            int(snap.get("visible_message_count") or 0),
                            int(snap.get("document_section_count") or 0),
                            ctx_json,
                            str(snap.get("created_at") or now),
                        ),
                    )

                ai_raw = exp_in.get("ai_report")
                if ai_raw is None and exp_in.get("ai_report_json"):
                    try:
                        ai_raw = json.loads(str(exp_in["ai_report_json"]))
                    except Exception:
                        ai_raw = None
                if isinstance(ai_raw, dict):
                    ai_copy = json.loads(json.dumps(ai_raw))
                    for list_key in ("story", "what_worked", "what_went_wrong"):
                        if isinstance(ai_copy.get(list_key), list):
                            for item in ai_copy[list_key]:
                                if isinstance(item, dict) and isinstance(item.get("evidence_ids"), list):
                                    new_ids = []
                                    for old_id in item["evidence_ids"]:
                                        try:
                                            oid = int(old_id)
                                            if oid in msg_id_map:
                                                new_ids.append(msg_id_map[oid])
                                        except (TypeError, ValueError):
                                            pass
                                    item["evidence_ids"] = new_ids
                    conn.execute(
                        "UPDATE experiments SET ai_report_json = ? WHERE id = ?",
                        (json.dumps(ai_copy, ensure_ascii=False), exp_id),
                    )

                conn.commit()
            finally:
                conn.close()
        return self.get_experiment_full(exp_id)  # type: ignore[return-value]

    def delete_experiment(self, exp_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM experiments WHERE id = ?", (exp_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()
