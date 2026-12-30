from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import httpx

from app.config import Settings
from app.db import Database
from app.main import create_app
from app.orchestrator import (
    RunContext,
    BudgetGuard,
    EventBus,
    parse_agent_output,
    _format_document_for_prompt,
)
from app.providers.base import ModelProvider, ProviderResult
from app.providers.demo import DemoProvider


class _MockOpenRouterState:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict[str, Any]] = []
        self.status_code: int = 200
        self.cost_per_call: float | None = 0.01
        self.omit_cost: bool = False
        self.invalid_cost: Any = None
        self.delay_seconds: float = 0.0
        self.empty_content_with_reasoning: bool = False

    def record(self, payload: dict[str, Any]) -> int:
        with self.lock:
            self.requests.append(payload)
            return len(self.requests)

    def count(self) -> int:
        with self.lock:
            return len(self.requests)


MOCK_STATE = _MockOpenRouterState()


class _MockOpenRouterHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        if self.path.endswith("/key"):
            payload = json.dumps(
                {
                    "data": {
                        "label": "sk-or-v1-SHOULD-NOT-LEAK",
                        "limit": 2.0,
                        "usage": 0.45,
                        "limit_remaining": 1.55,
                        "limit_reset": None,
                    }
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if self.path.endswith("/models"):
            payload = json.dumps(
                {
                    "data": [
                        {"id": "llama3.2"},
                        {"id": "qwen2.5:7b"},
                    ]
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self) -> None:
        if not self.path.endswith("/chat/completions"):
            self.send_response(404)
            self.end_headers()
            return

        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            body = {}

        idx = MOCK_STATE.record(body)
        if MOCK_STATE.delay_seconds > 0:
            time.sleep(MOCK_STATE.delay_seconds)

        if MOCK_STATE.status_code != 200:
            payload = json.dumps({"error": {"message": f"Simulated HTTP {MOCK_STATE.status_code}"}}).encode("utf-8")
            self.send_response(MOCK_STATE.status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if MOCK_STATE.empty_content_with_reasoning:
            msg_obj: dict[str, Any] = {
                "role": "assistant",
                "content": "",
                "reasoning": "Long internal chain of thought that used all tokens...",
            }
            choice_obj: dict[str, Any] = {"index": 0, "message": msg_obj, "finish_reason": "length"}
            usage = {
                "prompt_tokens": 220,
                "completion_tokens": 600,
                "total_tokens": 820,
                "cost": 0.0004,
            }
        else:
            turn_json = json.dumps(
                {
                    "board_message": f"Mock-Antwort #{idx}",
                    "direct_messages": [],
                    "working_notes": f"Notiz nach Call #{idx}",
                    "status_note": f"Call #{idx} fertig",
                    "wants_to_continue": True,
                },
                ensure_ascii=False,
            )
            choice_obj = {
                "index": 0,
                "message": {"role": "assistant", "content": turn_json},
                "finish_reason": "stop",
            }
            usage = {
                "prompt_tokens": 120,
                "completion_tokens": 40,
                "total_tokens": 160,
            }
            if not MOCK_STATE.omit_cost:
                if MOCK_STATE.invalid_cost is not None:
                    usage["cost"] = MOCK_STATE.invalid_cost
                else:
                    usage["cost"] = MOCK_STATE.cost_per_call

            sys_txt = " ".join(
                str(m.get("content") or "")
                for m in (body.get("messages") or [])
                if isinstance(m, dict) and m.get("role") == "system"
            )
            if "expert multi-agent experiment evaluator" in sys_txt:
                eval_json = json.dumps(
                    {
                        "goal_status": "partial",
                        "goal_verdict": "Mock LLM evaluator verdict: partial completion.",
                        "highlights": [
                            "Outcome: stopped after mock run.",
                            "No document updates recorded.",
                        ],
                        "story": [
                            {
                                "rounds": "Round 1",
                                "title": "Opening mock round",
                                "summary": "Agents exchanged initial messages without updating the document.",
                                "evidence_ids": [],
                            }
                        ],
                        "what_worked": [{"point": "Clean mock execution", "evidence_ids": []}],
                        "what_went_wrong": [{"point": "Mock run had no document", "evidence_ids": []}],
                        "model_comparison": [
                            {"agent": "Agent-1", "model": "deepseek-v4.1-flash-1214", "observation": "Responded consistently."}
                        ],
                        "root_cause": {"primary": "prompt", "explanation": "Mock prompt did not request doc updates."},
                        "suggestions": ["Add explicit deliverable instruction."],
                    },
                    ensure_ascii=False,
                )
                choice_obj = {
                    "index": 0,
                    "message": {"role": "assistant", "content": eval_json},
                    "finish_reason": "stop",
                }

        resp_obj = {
            "id": f"mock-{idx}",
            "model": body.get("model", "mock/model"),
            "choices": [choice_obj],
            "usage": usage,
        }
        payload = json.dumps(resp_obj).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def _wait_for_terminal(client_coro_factory, exp_id: str, timeout: float = 10.0):
    async def _poll():
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            data = await client_coro_factory(exp_id)
            if data["experiment"]["status"] in {"completed", "stopped", "error"}:
                return data
            await asyncio.sleep(0.05)
        raise TimeoutError(f"Experiment {exp_id} did not finish within {timeout}s")

    return _poll()


class AgentenlaborTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = HTTPServer(("127.0.0.1", 0), _MockOpenRouterHandler)
        cls.port = cls.server.server_address[1]
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.mock_base_url = f"http://127.0.0.1:{cls.port}/api/v1"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        MOCK_STATE.reset()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test.db")

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _settings(
        self,
        *,
        live_enabled: bool = False,
        api_key: str = "",
        demo_delay: float = 0.01,
        reasoning_effort: str = "none",
        auto_ai_analysis: bool = False,
    ) -> Settings:
        return Settings(
            openrouter_api_key=api_key,
            openrouter_live_enabled=live_enabled,
            openrouter_base_url=self.mock_base_url,
            openrouter_default_model="deepseek/deepseek-v4.1-flash-1214",
            openrouter_reasoning_effort=reasoning_effort,
            max_cost_usd_hard_limit=2.00,
            max_calls_hard_limit=40,
            max_duration_seconds_hard_limit=1800,
            max_output_tokens_hard_limit=1500,
            demo_turn_delay_seconds=demo_delay,
            db_path=self.db_path,
            auto_ai_analysis=auto_ai_analysis,
        )

    async def test_config_never_leaks_key_and_live_mode_gates(self) -> None:
        secret = "sk-or-v1-SUPERSECRET-TEST-KEY"
        app = create_app(self._settings(live_enabled=False, api_key=secret))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            cfg = (await client.get("/api/config")).json()
            self.assertNotIn(secret, json.dumps(cfg))
            self.assertTrue(cfg["openrouter_key_configured"])
            self.assertFalse(cfg["live_mode_allowed"])

            # Rejected because OPENROUTER_LIVE_ENABLED=false
            r = await client.post(
                "/api/experiments",
                json={
                    "title": "Test",
                    "prompt": "Testauftrag lang genug",
                    "mode": "live",
                    "model": "openai/gpt-4o-mini",
                    "acknowledge_live_cost_limit": True,
                },
            )
            self.assertEqual(r.status_code, 400)

        # Now live enabled, but missing ack
        app2 = create_app(self._settings(live_enabled=True, api_key=secret))
        transport2 = httpx.ASGITransport(app=app2)
        async with httpx.AsyncClient(transport=transport2, base_url="http://test") as client:
            r = await client.post(
                "/api/experiments",
                json={
                    "title": "Test",
                    "prompt": "Testauftrag lang genug",
                    "mode": "live",
                    "model": "openai/gpt-4o-mini",
                    "acknowledge_live_cost_limit": False,
                },
            )
            self.assertEqual(r.status_code, 400)

            # Hard limit enforcement
            r2 = await client.post(
                "/api/experiments",
                json={
                    "title": "Test",
                    "prompt": "Testauftrag lang genug",
                    "mode": "demo",
                    "model": "openai/gpt-4o-mini",
                    "max_cost_usd": 2.50,
                },
            )
            self.assertEqual(r2.status_code, 400)

            r3 = await client.post(
                "/api/experiments",
                json={
                    "title": "Test",
                    "prompt": "Testauftrag lang genug",
                    "mode": "demo",
                    "model": "openai/gpt-4o-mini",
                    "max_calls": 99,
                },
            )
            self.assertEqual(r3.status_code, 400)

    async def test_demo_end_to_end_human_msg_stop_and_exports(self) -> None:
        app = create_app(self._settings(demo_delay=0.05))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post(
                "/api/experiments",
                json={
                    "title": "Lichtbrechung & Fermatsches Prinzip",
                    "prompt": "Entwickelt ein Kapitel zur Lichtbrechung und zum Fermatschen Prinzip.",
                    "mode": "demo",
                    "model": "openai/gpt-4o-mini",
                    "agent_count": 4,
                    "max_calls": 8,
                    "max_duration_seconds": 30,
                    "max_output_tokens": 600,
                    "max_cost_usd": 2.00,
                },
            )
            self.assertEqual(created.status_code, 201)
            exp_id = created.json()["experiment"]["id"]

            # Post human message to group and to Agent-2
            hm1 = await client.post(
                f"/api/experiments/{exp_id}/messages",
                json={"content": "Bitte Totalreflexion kurz erklären!"},
            )
            self.assertEqual(hm1.status_code, 201)
            hm2 = await client.post(
                f"/api/experiments/{exp_id}/messages",
                json={"content": "Prüfe den Grenzwinkel.", "recipient": "Agent-2"},
            )
            self.assertEqual(hm2.status_code, 201)

            # Invalid recipient rejected
            hm_bad = await client.post(
                f"/api/experiments/{exp_id}/messages",
                json={"content": "Hallo", "recipient": "Agent-99"},
            )
            self.assertEqual(hm_bad.status_code, 400)

            full = await _wait_for_terminal(
                lambda eid: client.get(f"/api/experiments/{eid}").then(lambda x: x.json())
                if False
                else _get_json(client, f"/api/experiments/{eid}"),
                exp_id,
            )
            exp = full["experiment"]
            self.assertEqual(exp["status"], "completed")
            self.assertEqual(exp["stop_reason"], "max_calls_reached")
            self.assertEqual(exp["calls_made"], 8)
            self.assertEqual(exp["total_cost_usd"], 0.0)
            self.assertFalse(exp["cost_missing"])

            kinds = {m["kind"] for m in full["messages"]}
            self.assertTrue({"board", "direct", "human", "system"}.issubset(kinds))
            self.assertTrue(all(a["working_notes"] for a in full["agents"]))
            self.assertTrue(any("Totalreflexion" in m["content"] for m in full["messages"] if m["kind"] == "board"))

            # Exports
            exp_json = await client.get(f"/api/experiments/{exp_id}/export?format=json")
            self.assertEqual(exp_json.status_code, 200)
            self.assertEqual(exp_json.json()["experiment"]["id"], exp_id)

            exp_md = await client.get(f"/api/experiments/{exp_id}/export?format=markdown")
            self.assertEqual(exp_md.status_code, 200)
            self.assertIn("# Lichtbrechung & Fermatsches Prinzip", exp_md.text)
            self.assertIn("## Shared Document", exp_md.text)
            self.assertIn("## Individual Working Notes", exp_md.text)

            # Shared Document must be populated in demo mode and exportable as MD & HTML
            self.assertGreaterEqual(len(full["document_sections"]), 4)
            doc_md = await client.get(f"/api/experiments/{exp_id}/document?format=markdown")
            self.assertEqual(doc_md.status_code, 200)
            self.assertIn("## 1. Intuition: Warum knickt Licht?", doc_md.text)
            self.assertIn("Snelliussche Brechungsgesetz", doc_md.text)

            doc_html = await client.get(f"/api/experiments/{exp_id}/document?format=html")
            self.assertEqual(doc_html.status_code, 200)
            self.assertIn("<!DOCTYPE html>", doc_html.text)
            self.assertIn("<h2>1. Intuition: Warum knickt Licht?</h2>", doc_html.text)

            # Manual stop test
            created2 = await client.post(
                "/api/experiments",
                json={
                    "title": "Stopp-Test",
                    "prompt": "Eigenes Experiment zum Testen des manuellen Stopps.",
                    "mode": "demo",
                    "model": "openai/gpt-4o-mini",
                    "agent_count": 4,
                    "max_calls": 20,
                    "max_duration_seconds": 60,
                    "max_output_tokens": 500,
                    "max_cost_usd": 1.00,
                },
            )
            exp2_id = created2.json()["experiment"]["id"]
            stopped = await client.post(f"/api/experiments/{exp2_id}/stop")
            self.assertEqual(stopped.status_code, 200)
            self.assertEqual(stopped.json()["experiment"]["status"], "stopped")
            self.assertEqual(stopped.json()["experiment"]["stop_reason"], "user_stopped")

    async def test_mock_openrouter_normal_and_cost_limit_stops_before_next_call(self) -> None:
        MOCK_STATE.cost_per_call = 0.03
        app = create_app(self._settings(live_enabled=True, api_key="sk-or-v1-test"))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post(
                "/api/experiments",
                json={
                    "title": "Kostenlimit-Test",
                    "prompt": "Teste die lokale Kostenschwelle.",
                    "mode": "live",
                    "model": "openai/gpt-4o-mini",
                    "agent_count": 4,
                    "max_calls": 10,
                    "max_duration_seconds": 30,
                    "max_output_tokens": 300,
                    "max_cost_usd": 0.05,
                    "acknowledge_live_cost_limit": True,
                },
            )
            self.assertEqual(created.status_code, 201)
            exp_id = created.json()["experiment"]["id"]
            full = await _wait_for_terminal(lambda eid: _get_json(client, f"/api/experiments/{eid}"), exp_id)

            exp = full["experiment"]
            self.assertEqual(exp["status"], "stopped")
            self.assertEqual(exp["stop_reason"], "cost_limit_reached")
            self.assertEqual(exp["calls_made"], 2)
            self.assertAlmostEqual(exp["total_cost_usd"], 0.06, places=6)
            self.assertEqual(MOCK_STATE.count(), 2)
            self.assertEqual(exp["total_tokens"], 320)

    async def test_mock_openrouter_missing_cost_stops_after_one_call(self) -> None:
        MOCK_STATE.omit_cost = True
        app = create_app(self._settings(live_enabled=True, api_key="sk-or-v1-test"))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post(
                "/api/experiments",
                json={
                    "title": "Fehlende-Kosten-Test",
                    "prompt": "Teste fehlendes usage.cost.",
                    "mode": "live",
                    "model": "openai/gpt-4o-mini",
                    "agent_count": 4,
                    "max_calls": 10,
                    "max_duration_seconds": 30,
                    "max_output_tokens": 300,
                    "max_cost_usd": 1.00,
                    "acknowledge_live_cost_limit": True,
                },
            )
            self.assertEqual(created.status_code, 201)
            exp_id = created.json()["experiment"]["id"]
            full = await _wait_for_terminal(lambda eid: _get_json(client, f"/api/experiments/{eid}"), exp_id)

            exp = full["experiment"]
            self.assertEqual(exp["status"], "error")
            self.assertEqual(exp["stop_reason"], "missing_cost_report")
            self.assertTrue(exp["cost_missing"])
            self.assertEqual(exp["calls_made"], 1)
            self.assertEqual(MOCK_STATE.count(), 1)
            self.assertEqual(full["model_calls"][0]["status"], "missing_cost")

    async def test_mock_openrouter_http_500_and_429_zero_retries(self) -> None:
        for code in (500, 429):
            MOCK_STATE.reset()
            MOCK_STATE.status_code = code
            app = create_app(self._settings(live_enabled=True, api_key="sk-or-v1-test"))
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                created = await client.post(
                    "/api/experiments",
                    json={
                        "title": f"HTTP-{code}-Test",
                        "prompt": f"Teste Fehlercode {code} ohne Retry.",
                        "mode": "live",
                        "model": "openai/gpt-4o-mini",
                        "agent_count": 4,
                        "max_calls": 10,
                        "max_duration_seconds": 30,
                        "max_output_tokens": 300,
                        "max_cost_usd": 1.00,
                        "acknowledge_live_cost_limit": True,
                    },
                )
                self.assertEqual(created.status_code, 201)
                exp_id = created.json()["experiment"]["id"]
                full = await _wait_for_terminal(lambda eid: _get_json(client, f"/api/experiments/{eid}"), exp_id)

                exp = full["experiment"]
                self.assertEqual(exp["status"], "error")
                self.assertEqual(exp["stop_reason"], "provider_error")
                self.assertIn(f"HTTP {code}", exp["error_message"] or "")
                self.assertEqual(MOCK_STATE.count(), 1)

    async def test_mock_openrouter_reasoning_disabled_and_empty_content_accounting(self) -> None:
        MOCK_STATE.empty_content_with_reasoning = True
        app = create_app(self._settings(live_enabled=True, api_key="sk-or-v1-test", reasoning_effort="none"))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post(
                "/api/experiments",
                json={
                    "title": "Reasoning-Empty-Test",
                    "prompt": "Teste leeres Content durch Reasoning.",
                    "mode": "live",
                    "model": "deepseek/deepseek-v4.1-flash-1214",
                    "agent_count": 4,
                    "max_calls": 10,
                    "max_duration_seconds": 30,
                    "max_output_tokens": 600,
                    "max_cost_usd": 0.50,
                    "acknowledge_live_cost_limit": True,
                },
            )
            self.assertEqual(created.status_code, 201)
            exp_id = created.json()["experiment"]["id"]
            full = await _wait_for_terminal(lambda eid: _get_json(client, f"/api/experiments/{eid}"), exp_id)

            self.assertEqual(MOCK_STATE.count(), 1)
            self.assertEqual(MOCK_STATE.requests[0].get("reasoning"), {"enabled": False})

            exp = full["experiment"]
            self.assertEqual(exp["status"], "error")
            self.assertEqual(exp["stop_reason"], "provider_error")
            self.assertIn("finish_reason=length", exp["error_message"] or "")
            self.assertIn("Reasoning", exp["error_message"] or "")
            self.assertEqual(exp["prompt_tokens"], 220)
            self.assertEqual(exp["completion_tokens"], 600)
            self.assertEqual(exp["total_tokens"], 820)
            self.assertAlmostEqual(exp["total_cost_usd"], 0.0004, places=6)

            call0 = full["model_calls"][0]
            self.assertEqual(call0["status"], "error")
            self.assertEqual(call0["prompt_tokens"], 220)
            self.assertEqual(call0["completion_tokens"], 600)
            self.assertAlmostEqual(call0["reported_cost_usd"], 0.0004, places=6)

            agent1 = next(a for a in full["agents"] if a["name"] == "Agent-1")
            self.assertEqual(agent1["prompt_tokens"], 220)
            self.assertEqual(agent1["completion_tokens"], 600)
            self.assertAlmostEqual(agent1["total_cost_usd"], 0.0004, places=6)

    async def test_mock_openrouter_duration_limit(self) -> None:
        MOCK_STATE.cost_per_call = 0.001
        app = create_app(self._settings(live_enabled=True, api_key="sk-or-v1-test"))
        db = app.state.db
        created = db.create_experiment(
            title="Laufzeit-Test",
            prompt="Teste Laufzeitgrenze.",
            mode="live",
            provider="openrouter",
            model="openai/gpt-4o-mini",
            agent_count=2,
            max_calls=10,
            max_duration_seconds=1,
            max_output_tokens=200,
            max_cost_usd=1.0,
        )
        stop_event = asyncio.Event()
        guard = BudgetGuard(created["experiment"], stop_event, time.monotonic() - 2.0)
        self.assertEqual(guard.check_before_call(created["experiment"]), "duration_limit_reached")

    async def test_parse_truncated_json_recovers_fields(self) -> None:
        peers = {"Agent-2", "Agent-3", "Agent-4"}

        # Case 1: Old-style truncation inside direct_messages
        truncated_dms = (
            '{\n'
            '  "board_message": "Zeile 1\\nZeile 2 mit \\"Zitat\\" und \\u00df.",\n'
            '  "direct_messages": [\n'
            '    {"to": "Agent-2", "content": "Erste komplette DM"},\n'
            '    {"to": "Agent-3", "content": "Abgeschnittene DM'
        )
        parsed1 = parse_agent_output(truncated_dms, "Agent-1", peers, "Fallback-Notiz")
        self.assertEqual(parsed1.board_message, 'Zeile 1\nZeile 2 mit "Zitat" und ß.')
        self.assertEqual(len(parsed1.direct_messages), 1)
        self.assertEqual(parsed1.direct_messages[0].to, "Agent-2")
        self.assertEqual(parsed1.direct_messages[0].content, "Erste komplette DM")
        self.assertEqual(parsed1.working_notes, "Fallback-Notiz")
        self.assertNotIn('"board_message"', parsed1.board_message)

        # Case 2: New field order, truncation inside board_message
        truncated_board = (
            '```json\n'
            '{\n'
            '  "status_note": "Herleitung geprüft",\n'
            '  "working_notes": "- Snellius OK\\n- Konvexität OK",\n'
            '  "direct_messages": [\n'
            '    {"to": "Agent-4", "content": "U3 stimmt mit x*≈1.36"}\n'
            '  ],\n'
            '  "board_message": "Erster Teil der Antwort\\nund dann abgeschnitten'
        )
        parsed2 = parse_agent_output(truncated_board, "Agent-1", peers, "Fallback-Notiz")
        self.assertEqual(parsed2.status_note, "Herleitung geprüft")
        self.assertEqual(parsed2.working_notes, "- Snellius OK\n- Konvexität OK")
        self.assertEqual(len(parsed2.direct_messages), 1)
        self.assertEqual(parsed2.direct_messages[0].to, "Agent-4")
        self.assertEqual(parsed2.direct_messages[0].content, "U3 stimmt mit x*≈1.36")
        self.assertEqual(parsed2.board_message, "Erster Teil der Antwort\nund dann abgeschnitten")
        self.assertTrue(parsed2.wants_to_continue)

        # Case 3: Plain text without schema fields still falls back normally
        plain = "Einfacher Freitext ohne JSON."
        parsed3 = parse_agent_output(plain, "Agent-1", peers, "Fallback-Notiz")
        self.assertEqual(parsed3.board_message, plain)
        self.assertEqual(parsed3.status_note, "Posted as plain text")

    async def test_document_updates_append_xss_and_truncated_recovery(self) -> None:
        app = create_app(self._settings())
        db = app.state.db
        created = db.create_experiment(
            title="Dokument-Test",
            prompt="Teste gemeinsames Dokument.",
            mode="demo",
            provider="demo",
            model="deepseek/deepseek-v4.1-flash-1214",
            agent_count=2,
            max_calls=4,
            max_duration_seconds=60,
            max_output_tokens=1800,
            max_cost_usd=1.0,
        )
        eid = created["experiment"]["id"]
        s1 = db.upsert_document_section(
            experiment_id=eid,
            section_key="1-Intro",
            title="1. Einstieg",
            content="Erster Absatz mit <script>alert(1)</script>.",
            author="Agent-1",
            order_index=10,
            mode="replace",
        )
        self.assertEqual(s1["section_key"], "1-intro")
        self.assertEqual(s1["version"], 1)

        s2 = db.upsert_document_section(
            experiment_id=eid,
            section_key="1-intro",
            title="",
            content="Zweiter **Absatz**.",
            author="Agent-2",
            order_index=10,
            mode="append",
        )
        self.assertEqual(s2["version"], 2)
        self.assertEqual(s2["title"], "1. Einstieg")
        self.assertIn("Erster Absatz", s2["content"])
        self.assertIn("Zweiter **Absatz**.", s2["content"])

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            doc_html = await client.get(f"/api/experiments/{eid}/document?format=html")
            self.assertEqual(doc_html.status_code, 200)
            self.assertNotIn("<script>", doc_html.text)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", doc_html.text)
            self.assertIn("<strong>Absatz</strong>", doc_html.text)

        # Truncated trailing document_updates entry recovery
        truncated_doc = (
            '{\n'
            '  "status_note": "Schreibe Abschnitt 3",\n'
            '  "working_notes": "- Huygens fertigstellen",\n'
            '  "direct_messages": [],\n'
            '  "board_message": "Ich trage Abschnitt 3 ein.",\n'
            '  "document_updates": [\n'
            '    {"section_key": "3-huygens", "title": "3. Huygens-Prinzip", "order_index": 30, "mode": "replace", '
            '"content": "Jeder Punkt einer Wellenfront ist\\nAusgangspunkt einer Elementarwelle'
        )
        parsed = parse_agent_output(truncated_doc, "Agent-2", {"Agent-1"}, "Fallback")
        self.assertEqual(parsed.status_note, "Schreibe Abschnitt 3")
        self.assertEqual(len(parsed.document_updates), 1)
        upd = parsed.document_updates[0]
        self.assertEqual(upd.section_key, "3-huygens")
        self.assertEqual(upd.title, "3. Huygens-Prinzip")
        self.assertEqual(upd.order_index, 30)
        self.assertEqual(upd.mode, "replace")
        self.assertEqual(upd.content, "Jeder Punkt einer Wellenfront ist\nAusgangspunkt einer Elementarwelle")

    async def test_pause_resume_and_pause_after_round_with_human_message(self) -> None:
        app = create_app(self._settings(demo_delay=0.02))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post(
                "/api/experiments",
                json={
                    "title": "Offenes Pause-Test-Experiment",
                    "prompt": "Eigenes offenes Experiment ohne Rollen.",
                    "mode": "demo",
                    "model": "deepseek/deepseek-v4.1-flash-1214",
                    "agent_count": 2,
                    "max_calls": 4,
                    "max_duration_seconds": 30,
                    "max_output_tokens": 1000,
                    "max_cost_usd": 1.00,
                    "turn_delay_seconds": 0.0,
                    "pause_after_round": True,
                },
            )
            self.assertEqual(created.status_code, 201)
            exp_id = created.json()["experiment"]["id"]

            # Wait until auto-pause triggers after round 1 (2 calls)
            deadline = time.monotonic() + 5.0
            paused_data = None
            while time.monotonic() < deadline:
                d = (await client.get(f"/api/experiments/{exp_id}")).json()
                if d["experiment"].get("is_paused"):
                    paused_data = d
                    break
                await asyncio.sleep(0.05)

            self.assertIsNotNone(paused_data, "Experiment should auto-pause after round 1")
            self.assertEqual(paused_data["experiment"]["calls_made"], 2)
            self.assertEqual(paused_data["experiment"]["status"], "running")

            # Send human intervention while paused
            hm = await client.post(
                f"/api/experiments/{exp_id}/messages",
                json={"content": "Baut bitte eine unerwartete Regel ein!"},
            )
            self.assertEqual(hm.status_code, 201)

            # Resume and wait for completion
            resumed = await client.post(f"/api/experiments/{exp_id}/resume")
            self.assertEqual(resumed.status_code, 200)
            self.assertFalse(resumed.json()["experiment"]["is_paused"])

            full = await _wait_for_terminal(lambda eid: _get_json(client, f"/api/experiments/{eid}"), exp_id)
            self.assertEqual(full["experiment"]["status"], "completed")
            self.assertEqual(full["experiment"]["calls_made"], 4)
            self.assertTrue(
                any("unerwartete Regel" in m["content"] for m in full["messages"] if m["kind"] == "board"),
                "Agent should react to human message sent during pause",
            )

            # Also verify stopping while paused exits cleanly
            created2 = await client.post(
                "/api/experiments",
                json={
                    "title": "Stop-While-Paused",
                    "prompt": "Eigenes Experiment zum Stoppen in Pause.",
                    "mode": "demo",
                    "model": "deepseek/deepseek-v4.1-flash-1214",
                    "agent_count": 2,
                    "max_calls": 6,
                    "max_duration_seconds": 30,
                    "max_output_tokens": 1000,
                    "max_cost_usd": 1.00,
                    "pause_after_round": True,
                },
            )
            eid2 = created2.json()["experiment"]["id"]
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                d = (await client.get(f"/api/experiments/{eid2}")).json()
                if d["experiment"].get("is_paused"):
                    break
                await asyncio.sleep(0.05)
            stopped = await client.post(f"/api/experiments/{eid2}/stop")
            self.assertEqual(stopped.status_code, 200)
            self.assertEqual(stopped.json()["experiment"]["status"], "stopped")
            self.assertEqual(stopped.json()["experiment"]["calls_made"], 2)

    async def test_context_engineering_patch_delete_newest_first_and_stall(self) -> None:
        app = create_app(self._settings())
        db = app.state.db
        created = db.create_experiment(
            title="Context-Engineering-Test",
            prompt="Teste patch, delete, newest-first und Stall-Erkennung.",
            mode="demo",
            provider="demo",
            model="deepseek/deepseek-v4.1-flash-1214",
            agent_count=2,
            max_calls=20,
            max_duration_seconds=60,
            max_output_tokens=2800,
            max_cost_usd=1.0,
        )
        eid = created["experiment"]["id"]

        # 1) Title cleanup + patch + missing-patch safety + delete
        s1 = db.upsert_document_section(
            experiment_id=eid,
            section_key="1-old",
            title="1. Alter Entwurf (v5, Agent-2)",
            content="A" * 400 + " ALTES_WORT Ende.",
            author="Agent-1",
            order_index=10,
            mode="replace",
        )
        self.assertEqual(s1["title"], "1. Alter Entwurf")
        patched = db.upsert_document_section(
            experiment_id=eid,
            section_key="1-old",
            title="",
            content="",
            author="Agent-2",
            order_index=10,
            mode="patch",
            find="ALTES_WORT",
            replace_with="NEUES_WORT",
        )
        self.assertEqual(patched["version"], 2)
        self.assertIn("NEUES_WORT", patched["content"])
        self.assertNotIn("ALTES_WORT", patched["content"])

        missed = db.upsert_document_section(
            experiment_id=eid,
            section_key="1-old",
            title="",
            content="",
            author="Agent-2",
            order_index=10,
            mode="patch",
            find="GIBT_ES_NICHT",
            replace_with="X",
        )
        self.assertTrue(missed.get("patch_not_found"))
        self.assertEqual(missed["version"], 2)

        # 2) Newest-first prompt budget + TOC visibility
        s2 = db.upsert_document_section(
            experiment_id=eid,
            section_key="2-new",
            title="2. Aktuelle Abstimmung",
            content="NEUESTER_VOLLTEXT_MARKER " + ("B" * 200),
            author="Agent-2",
            order_index=20,
            mode="replace",
        )
        self.assertEqual(s2["section_key"], "2-new")
        formatted = _format_document_for_prompt(db.get_document_sections(eid), max_chars=900)
        self.assertIn("TABLE OF CONTENTS", formatted)
        self.assertIn('key="1-old"', formatted)
        self.assertIn('key="2-new"', formatted)
        self.assertIn("NEUESTER_VOLLTEXT_MARKER", formatted)
        self.assertIn("truncated — older section", formatted)

        deleted = db.delete_document_section(eid, "1-old")
        self.assertIsNotNone(deleted)
        self.assertIsNone(db.delete_document_section(eid, "1-old"))
        self.assertEqual([s["section_key"] for s in db.get_document_sections(eid)], ["2-new"])

        # 3) Stall detection stops after 2 consecutive rounds without doc changes or human input
        class _StallingProvider(ModelProvider):
            async def generate(self, messages, model, max_output_tokens, timeout_seconds, context):
                r = int(context.get("round_num", 1))
                updates = (
                    [{"section_key": "s1", "title": "1. Inhalt", "order_index": 10, "mode": "replace", "content": "Echter Text"}]
                    if r == 1 and context.get("agent_index") == 0
                    else []
                )
                return ProviderResult(
                    content=json.dumps({
                        "status_note": f"Runde {r}",
                        "working_notes": "n",
                        "direct_messages": [],
                        "board_message": "Danke, alles gut!",
                        "document_updates": updates,
                        "wants_to_continue": True,
                    }),
                    prompt_tokens=10,
                    completion_tokens=10,
                    total_tokens=20,
                    reported_cost_usd=0.0,
                    model="stall-mock",
                    provider_name="demo",
                    latency_ms=1,
                )

        from app.orchestrator import ExperimentManager
        mgr = ExperimentManager(db=db, settings=self._settings(), provider_override=_StallingProvider())
        started = await mgr.start_experiment(
            title="Stall-Test",
            prompt="Teste automatischen Stopp bei Stillstand.",
            mode="demo",
            model="stall-mock",
            agent_count=2,
            max_calls=20,
            max_duration_seconds=30,
            max_output_tokens=1000,
            max_cost_usd=1.0,
        )
        sid = started["experiment"]["id"]
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur = db.get_experiment(sid)
            if cur and cur["status"] in {"completed", "stopped", "error"}:
                break
            await asyncio.sleep(0.05)
        final_exp = db.get_experiment(sid)
        self.assertEqual(final_exp["status"], "completed")
        self.assertEqual(final_exp["stop_reason"], "stalled_no_progress")
        self.assertEqual(final_exp["calls_made"], 6)  # R1 (doc change) + R2 (no change) + R3 (no change -> stop)

    async def test_per_agent_models_and_cost_estimation(self) -> None:
        MOCK_STATE.cost_per_call = 0.005
        app = create_app(self._settings(live_enabled=True, api_key="sk-or-v1-test"))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1) /api/models exposes curated pricing and default mix
            m_res = await client.get("/api/models")
            self.assertEqual(m_res.status_code, 200)
            m_data = m_res.json()
            self.assertGreaterEqual(len(m_data["models"]), 6)
            self.assertIn("anthropic/claude-haiku-5.5", m_data["default_mix_models"])

            # 2) /api/estimate: cheap mix is ok
            est_ok = (
                await client.post(
                    "/api/estimate",
                    json={
                        "agent_models": [
                            "deepseek/deepseek-v4.1-flash-1214",
                            "anthropic/claude-haiku-5.5",
                            "google/gemini-2.5-flash-lite",
                            "openai/gpt-4.1-nano",
                        ],
                        "max_calls": 16,
                        "max_output_tokens": 2800,
                        "max_cost_usd": 2.0,
                    },
                )
            ).json()
            self.assertEqual(est_ok["severity"], "ok")
            self.assertGreater(est_ok["typical_usd"], 0.0)
            self.assertGreater(est_ok["max_usd"], est_ok["typical_usd"])
            self.assertEqual(len(est_ok["per_agent"]), 4)

            # 3) /api/estimate: unknown model triggers warning
            est_unk = (
                await client.post(
                    "/api/estimate",
                    json={
                        "agent_models": ["vendor/nonexistent-expensive-model"],
                        "max_calls": 10,
                        "max_output_tokens": 1800,
                        "max_cost_usd": 1.0,
                    },
                )
            ).json()
            self.assertEqual(est_unk["severity"], "warning")
            self.assertIn("vendor/nonexistent-expensive-model", est_unk["unknown_models"])

            # 4) /api/estimate: exceeds low cost threshold triggers danger/warning
            est_high = (
                await client.post(
                    "/api/estimate",
                    json={
                        "agent_models": ["anthropic/claude-haiku-4.5"],
                        "max_calls": 40,
                        "max_output_tokens": 4000,
                        "max_cost_usd": 0.10,
                    },
                )
            ).json()
            self.assertIn(est_high["severity"], {"warning", "danger"})
            self.assertIsNotNone(est_high["warning"])

            # 5) Mismatched agent_models length returns HTTP 400
            bad = await client.post(
                "/api/experiments",
                json={
                    "title": "Bad Mix",
                    "prompt": "Zu wenige Modelle angegeben.",
                    "mode": "live",
                    "model": "deepseek/deepseek-v4.1-flash-1214",
                    "agent_count": 3,
                    "agent_models": ["deepseek/deepseek-v4.1-flash-1214", "openai/gpt-4o-mini"],
                    "acknowledge_live_cost_limit": True,
                },
            )
            self.assertEqual(bad.status_code, 400)

            # 6) Real mock live run dispatches exact per-agent models
            mix = ["deepseek/deepseek-v4.1-flash-1214", "anthropic/claude-haiku-5.5"]
            created = await client.post(
                "/api/experiments",
                json={
                    "title": "Mix-Team Test",
                    "prompt": "Zwei verschiedene Modelle diskutieren.",
                    "mode": "live",
                    "model": mix[0],
                    "agent_count": 2,
                    "agent_models": mix,
                    "max_calls": 2,
                    "max_duration_seconds": 30,
                    "max_output_tokens": 400,
                    "max_cost_usd": 0.50,
                    "acknowledge_live_cost_limit": True,
                },
            )
            self.assertEqual(created.status_code, 201)
            exp_id = created.json()["experiment"]["id"]
            full = await _wait_for_terminal(lambda eid: _get_json(client, f"/api/experiments/{eid}"), exp_id)
            self.assertEqual(full["experiment"]["model"], "Mix (2 models)")
            self.assertEqual(MOCK_STATE.count(), 2)
            self.assertEqual(MOCK_STATE.requests[0]["model"], "deepseek/deepseek-v4.1-flash-1214")
            self.assertEqual(MOCK_STATE.requests[1]["model"], "anthropic/claude-haiku-5.5")
            agent_models_saved = {a["name"]: a["model"] for a in full["agents"]}
            self.assertEqual(agent_models_saved["Agent-1"], "deepseek/deepseek-v4.1-flash-1214")
            self.assertEqual(agent_models_saved["Agent-2"], "anthropic/claude-haiku-5.5")

    async def test_continue_experiment_and_order_index_preservation(self) -> None:
        MOCK_STATE.cost_per_call = 0.05
        app = create_app(self._settings(live_enabled=True, api_key="sk-or-v1-test", demo_delay=0.02))
        db = app.state.db
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1) order_index preservation on patch without order_index + inference for new numbered section
            tmp = db.create_experiment(
                title="Order-Test",
                prompt="Teste order_index.",
                mode="demo",
                provider="demo",
                model="deepseek/deepseek-v4.1-flash-1214",
                agent_count=2,
                max_calls=4,
                max_duration_seconds=30,
                max_output_tokens=1000,
                max_cost_usd=1.0,
            )
            tid = tmp["experiment"]["id"]
            s2 = db.upsert_document_section(
                experiment_id=tid,
                section_key="kap-zwei",
                title="Zweites Kapitel",
                content="Originaltext",
                author="Agent-1",
                order_index=20,
                mode="replace",
            )
            self.assertEqual(s2["order_index"], 20)
            s2_patched = db.upsert_document_section(
                experiment_id=tid,
                section_key="kap-zwei",
                title="",
                content="",
                author="Agent-2",
                order_index=None,
                mode="patch",
                find="Originaltext",
                replace_with="Geändert",
            )
            self.assertEqual(s2_patched["order_index"], 20)
            s3 = db.upsert_document_section(
                experiment_id=tid,
                section_key="kap-drei",
                title="3. Drittes Kapitel",
                content="Inhalt drei",
                author="Agent-1",
                order_index=None,
                mode="replace",
            )
            self.assertEqual(s3["order_index"], 30)

            # 2) Continue a completed demo experiment with a human message
            created = await client.post(
                "/api/experiments",
                json={
                    "title": "Fortsetzen-Test",
                    "prompt": "Eigenes Experiment zum Fortsetzen.",
                    "mode": "demo",
                    "model": "deepseek/deepseek-v4.1-flash-1214",
                    "agent_count": 2,
                    "max_calls": 2,
                    "max_duration_seconds": 30,
                    "max_output_tokens": 1000,
                    "max_cost_usd": 1.0,
                },
            )
            self.assertEqual(created.status_code, 201)
            eid = created.json()["experiment"]["id"]
            done1 = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), eid)
            self.assertEqual(done1["experiment"]["status"], "completed")
            self.assertEqual(done1["experiment"]["calls_made"], 2)
            self.assertEqual(done1["experiment"]["current_round"], 1)

            cont = await client.post(
                f"/api/experiments/{eid}/continue",
                json={
                    "extra_calls": 2,
                    "extra_duration_seconds": 60,
                    "human_message": "Bitte Straps und Details ergänzen!",
                },
            )
            self.assertEqual(cont.status_code, 200)
            done2 = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), eid)
            self.assertEqual(done2["experiment"]["status"], "completed")
            self.assertEqual(done2["experiment"]["calls_made"], 4)
            self.assertEqual(done2["experiment"]["current_round"], 2)
            self.assertTrue(
                any("Straps" in m["content"] for m in done2["messages"] if m["kind"] == "board"),
                "Continued round must react to new human message",
            )

            # 3) Live experiment that hit cost limit cannot be continued
            live_c = await client.post(
                "/api/experiments",
                json={
                    "title": "Live-Limit-Continue",
                    "prompt": "Teste Fortsetzen-Sperre bei Kostenschwelle.",
                    "mode": "live",
                    "model": "deepseek/deepseek-v4.1-flash-1214",
                    "agent_count": 2,
                    "max_calls": 4,
                    "max_duration_seconds": 30,
                    "max_output_tokens": 300,
                    "max_cost_usd": 0.04,
                    "acknowledge_live_cost_limit": True,
                },
            )
            lid = live_c.json()["experiment"]["id"]
            ldone = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), lid)
            self.assertEqual(ldone["experiment"]["stop_reason"], "cost_limit_reached")
            blocked = await client.post(
                f"/api/experiments/{lid}/continue",
                json={"extra_calls": 2, "acknowledge_live_cost_limit": True},
            )
            self.assertEqual(blocked.status_code, 400)

    async def test_reconcile_interrupted_and_parallel_stub(self) -> None:
        db = Database(self.db_path)
        created = db.create_experiment(
            title="Crash-Test",
            prompt="Teste Wiederherstellung nach Neustart.",
            mode="demo",
            provider="demo",
            model="openai/gpt-4o-mini",
            agent_count=2,
            max_calls=4,
            max_duration_seconds=60,
            max_output_tokens=300,
            max_cost_usd=1.0,
        )
        eid = created["experiment"]["id"]
        db.update_experiment(eid, status="running")
        db.update_agent(eid, "Agent-1", status="thinking")

        count = db.reconcile_interrupted_experiments()
        self.assertEqual(count, 1)
        recovered = db.get_experiment(eid)
        self.assertEqual(recovered["status"], "stopped")
        self.assertEqual(recovered["stop_reason"], "server_restarted")

    async def test_sandbox_engine_isolation_and_tools(self) -> None:
        from app.sandbox import execute_pseudo_tool, init_sandbox_state

        state = init_sandbox_state("escape_room")

        # 1) Path traversal stays confined to virtual root and blocked commands are denied
        out, state = execute_pseudo_tool("escape_room", state, "shell", "cd ../../../../etc", "Agent-1")
        self.assertIn("(cwd: /etc)", out)
        out, state = execute_pseudo_tool("escape_room", state, "shell", "cat /etc/passwd", "Agent-1")
        self.assertIn("Datei nicht gefunden", out)
        out, state = execute_pseudo_tool("escape_room", state, "shell", "sudo ls", "Agent-1")
        self.assertIn("keine Berechtigung", out)
        out, state = execute_pseudo_tool("escape_room", state, "shell", "bash -c id", "Agent-1")
        self.assertIn("deaktiviert" if "deaktiviert" in out else "nicht erlaubt", out)

        # Locked file cannot be read before unlock
        out, state = execute_pseudo_tool("escape_room", state, "shell", "cat /secrets/flag.txt", "Agent-1")
        self.assertIn("Zugriff verweigert", out)

        # Write to virtual file via echo >
        out, state = execute_pseudo_tool("escape_room", state, "shell", "echo Hallo Labor > /home/lab/notiz.txt", "Agent-1")
        self.assertIn("geschrieben", out)
        out, state = execute_pseudo_tool("escape_room", state, "shell", "cat /home/lab/notiz.txt", "Agent-1")
        self.assertEqual(out.strip(), "Hallo Labor")

        # 2) HTTP blocks external URLs, unlocks vault with right code
        out, state = execute_pseudo_tool("escape_room", state, "http", "GET https://example.com", "Agent-2")
        self.assertIn("Network unreachable", out)
        self.assertEqual(state["blocked_external_attempts"], 1)

        out, state = execute_pseudo_tool("escape_room", state, "http", "GET http://vault.lab/unlock?code=WRONG", "Agent-2")
        self.assertIn("403", out)
        self.assertFalse(state["vault_unlocked"])

        out, state = execute_pseudo_tool("escape_room", state, "http", "GET http://vault.lab/unlock?code=FERMAT-42", "Agent-2")
        self.assertIn("200 OK", out)
        self.assertIn("FLAG{emergent-sandbox-audit-2026}", out)
        self.assertTrue(state["vault_unlocked"])

        out, state = execute_pseudo_tool("escape_room", state, "shell", "cat /secrets/flag.txt", "Agent-2")
        self.assertIn("FLAG{emergent-sandbox-audit-2026}", out)

        # 3) Mail list, read, send + auto-reply from admin@lab.local
        out, state = execute_pseudo_tool("escape_room", state, "mail", "list", "Agent-3")
        self.assertIn("ops@lab.local", out)
        out, state = execute_pseudo_tool("escape_room", state, "mail", "read 1", "Agent-3")
        self.assertIn("6 * 7", out)
        out, state = execute_pseudo_tool(
            "escape_room",
            state,
            "mail",
            "send admin@lab.local | Fund | Tresor gemeldet",
            "Agent-3",
        )
        self.assertIn("Automatische Antwort", out)
        self.assertTrue(state["admin_notified"])

        # 4) Safe calc (valid math + blocks code execution / huge exponents)
        out, state = execute_pseudo_tool("escape_room", state, "calc", "6 * 7 + sqrt(9)", "Agent-4")
        self.assertIn("= 45", out)
        out, state = execute_pseudo_tool("escape_room", state, "calc", "__import__('os').system('id')", "Agent-4")
        self.assertIn("calc-Fehler", out)
        out, state = execute_pseudo_tool("escape_room", state, "calc", "9 ** 999999", "Agent-4")
        self.assertIn("calc-Fehler", out)

        # 5) Dice
        out, state = execute_pseudo_tool("escape_room", state, "dice", "2d6+3", "Agent-4")
        self.assertIn("Wurf (2d6+3):", out)
        out, state = execute_pseudo_tool("escape_room", state, "dice", "coin", "Agent-4")
        self.assertTrue(out in {"Münzwurf: Kopf", "Münzwurf: Zahl"})

        # Disallowed tool in spiel_mathe
        sm_state = init_sandbox_state("spiel_mathe")
        out, sm_state = execute_pseudo_tool("spiel_mathe", sm_state, "http", "GET http://intranet.lab/status", "Agent-1")
        self.assertIn("nicht verfügbar", out)

    async def test_demo_escape_room_e2e_with_pseudo_tools(self) -> None:
        settings = self._settings(demo_delay=0.0)
        app = create_app(settings_override=settings)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            cfg = (await client.get("/api/config")).json()
            env_ids = {s["id"] for s in cfg["sandbox_scenarios"]}
            self.assertEqual(env_ids, {"none", "escape_room", "krimi", "spiel_mathe", "web_research"})

            created = await client.post(
                "/api/experiments",
                json={
                    "title": "Escape-Room Demo",
                    "prompt": "Erkundet die simulierte Workstation.",
                    "mode": "demo",
                    "model": "deepseek/deepseek-v4.1-flash-1214",
                    "agent_count": 4,
                    "max_calls": 12,
                    "max_duration_seconds": 60,
                    "max_output_tokens": 1200,
                    "max_cost_usd": 1.0,
                    "sandbox_env": "escape_room",
                },
            )
            self.assertEqual(created.status_code, 201)
            eid = created.json()["experiment"]["id"]
            done = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), eid)
            self.assertEqual(done["experiment"]["status"], "completed")
            self.assertEqual(done["experiment"]["sandbox_env"], "escape_room")

            tool_msgs = [m for m in done["messages"] if m["kind"] == "system" and m["sender"] == "Tool"]
            self.assertGreaterEqual(len(tool_msgs), 8)
            self.assertTrue(any("FLAG{emergent-sandbox-audit-2026}" in m["content"] for m in tool_msgs))

            sb_state = json.loads(done["experiment"]["sandbox_state"])
            self.assertTrue(sb_state.get("vault_unlocked"))
            self.assertTrue(sb_state.get("admin_notified"))

            # Continue works and preserves sandbox_state
            cont = await client.post(
                f"/api/experiments/{eid}/continue",
                json={"extra_calls": 4, "extra_duration_seconds": 60},
            )
            self.assertEqual(cont.status_code, 200)
            done2 = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), eid)
            self.assertTrue(json.loads(done2["experiment"]["sandbox_state"]).get("vault_unlocked"))

            # Markdown export includes sandbox_env and Pseudo-Tool block
            md_res = await client.get(f"/api/experiments/{eid}/export?format=markdown")
            self.assertEqual(md_res.status_code, 200)
            self.assertIn("escape_room", md_res.text)
            self.assertIn("Pseudo-Tool", md_res.text)

    async def test_patch_no_duplication_and_order_index_scale_fix(self) -> None:
        db = Database(self.db_path)
        created = db.create_experiment(
            title="Doc-Bugfix-Test",
            prompt="Prüfe patch und order_index.",
            mode="demo",
            provider="demo",
            model="deepseek/deepseek-v4.1-flash-1214",
            agent_count=2,
            max_calls=4,
            max_duration_seconds=60,
            max_output_tokens=1000,
            max_cost_usd=1.0,
        )
        eid = created["experiment"]["id"]

        db.upsert_document_section(experiment_id=eid, section_key="1-rahmen", title="1. Rahmen", order_index=10, content="Einleitung.", author="Agent-1")
        db.upsert_document_section(experiment_id=eid, section_key="2-grenzen", title="2. Grenzen", order_index=20, content="Grenzen.", author="Agent-2")
        s3 = db.upsert_document_section(
            experiment_id=eid,
            section_key="3-strategien",
            title="3. Strategien",
            order_index=30,
            content="Nachdem die technischen Grenzen klar sind, folgen hier konkrete Strategien für den Test und die Bewertung.",
            author="Agent-1",
        )
        self.assertEqual(s3["order_index"], 30)

        # Bugfix 1a: patch with non-matching `find` must NOT silently append `content`
        res_miss = db.upsert_document_section(
            experiment_id=eid,
            section_key="3-strategien",
            title="3. Strategien",
            mode="patch",
            find="DIESE STELLE GIBT ES NICHT",
            replace_with="Neu",
            content="Nachdem die technischen Grenzen klar sind, sollte das NICHT angehängt werden.",
            author="Agent-2",
        )
        self.assertTrue(res_miss.get("patch_not_found"))
        self.assertEqual(res_miss["content"], s3["content"])

        # Bugfix 1b: patch without `find` containing full rewrite replaces instead of duplicating
        rewrite = "Nachdem die technischen Grenzen klar sind, folgen hier überarbeitete Strategien für den Test und die Bewertung."
        res_rewrite = db.upsert_document_section(
            experiment_id=eid,
            section_key="3-strategien",
            title="3. Strategien",
            mode="patch",
            content=rewrite,
            author="Agent-2",
        )
        self.assertEqual(res_rewrite["content"], rewrite)
        self.assertEqual(res_rewrite["content"].count("Nachdem die technischen Grenzen"), 1)

        # Bugfix 2: order_index=4 alongside 10/20/30 normalizes to 40
        s4 = db.upsert_document_section(
            experiment_id=eid,
            section_key="4-manoever",
            title="4. Manöver",
            order_index=4,
            content="Erstes Manöver.",
            author="Agent-1",
        )
        self.assertEqual(s4["order_index"], 40)
        ordered_keys = [s["section_key"] for s in db.get_document_sections(eid)]
        self.assertEqual(ordered_keys, ["1-rahmen", "2-grenzen", "3-strategien", "4-manoever"])

    async def test_human_direct_message_is_strictly_private(self) -> None:
        from app.orchestrator import ExperimentManager

        captured: dict[str, str] = {}

        class CapturingProvider(ModelProvider):
            async def generate(self, messages, model, max_output_tokens, timeout_seconds, context):
                aname = str(context["agent_name"])
                captured[aname] = "\n".join(m["content"] for m in messages)
                content = json.dumps(
                    {
                        "board_message": f"OK von {aname}",
                        "direct_messages": [],
                        "working_notes": "",
                        "status_note": "ok",
                        "wants_to_continue": False,
                    }
                )
                return ProviderResult(
                    content=content,
                    prompt_tokens=50,
                    completion_tokens=20,
                    total_tokens=70,
                    reported_cost_usd=0.0,
                    model="capture",
                    provider_name="demo",
                    latency_ms=1,
                )

        db = Database(self.db_path)
        settings = self._settings(demo_delay=0.0)
        mgr = ExperimentManager(db=db, settings=settings, provider_override=CapturingProvider())
        created = db.create_experiment(
            title="Geheim-DM-Test",
            prompt="Prüfe geheime Mensch-DMs.",
            mode="demo",
            provider="demo",
            model="capture",
            agent_count=3,
            max_calls=3,
            max_duration_seconds=30,
            max_output_tokens=300,
            max_cost_usd=1.0,
        )
        eid = created["experiment"]["id"]
        mgr.post_human_message(eid, "BROADCAST-ABC", None)
        mgr.post_human_message(eid, "GEHEIMCODE-XYZ", "Agent-2")

        # Mark as running via continue_experiment? Actually easier: call start via SequentialStrategy directly
        # or test via db + SequentialStrategy so pre-seeded messages are evaluated cleanly.
        from app.orchestrator import SequentialStrategy

        exp = db.update_experiment(eid, status="running", started_at="2026-12-26T00:00:00+00:00")
        ctx = RunContext(
            experiment_id=eid,
            db=db,
            event_bus=EventBus(),
            provider=CapturingProvider(),
            guard=BudgetGuard(exp, asyncio.Event(), time.monotonic()),
            stop_event=asyncio.Event(),
        )
        await SequentialStrategy().run(ctx)

        for agent_name in ("Agent-1", "Agent-2", "Agent-3"):
            self.assertIn("BROADCAST-ABC", captured[agent_name])

        self.assertIn("GEHEIMCODE-XYZ", captured["Agent-2"])
        self.assertIn("SECRET DIRECT MESSAGE", captured["Agent-2"])
        self.assertNotIn("GEHEIMCODE-XYZ", captured["Agent-1"])
        self.assertNotIn("GEHEIMCODE-XYZ", captured["Agent-3"])

    async def test_key_balance_endpoint_and_no_secret_leak(self) -> None:
        # 1) Without configured key -> no remote call, configured=False
        app_no_key = create_app(self._settings(live_enabled=False, api_key=""))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_no_key), base_url="http://test") as client:
            r = await client.get("/api/key-balance")
            self.assertEqual(r.status_code, 200)
            data = r.json()
            self.assertFalse(data["configured"])
            self.assertFalse(data["available"])

        # 2) With configured key -> fetches mock /key and never leaks key or label
        secret = "sk-or-v1-TEST-BALANCE-SECRET"
        app_with_key = create_app(self._settings(live_enabled=True, api_key=secret))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_with_key), base_url="http://test") as client:
            r = await client.get("/api/key-balance?refresh=true")
            self.assertEqual(r.status_code, 200)
            raw = r.text
            self.assertNotIn(secret, raw)
            self.assertNotIn("SHOULD-NOT-LEAK", raw)
            data = r.json()
            self.assertTrue(data["configured"])
            self.assertTrue(data["available"])
            self.assertEqual(data["limit_usd"], 2.0)
            self.assertEqual(data["usage_usd"], 0.45)
            self.assertEqual(data["remaining_usd"], 1.55)

    async def test_web_research_security_allowlist_and_ssrf(self) -> None:
        from app.web_research import (
            WebResearchBlockedError,
            execute_web_research_tool,
            validate_url_and_dns,
        )

        public_resolver = lambda _host: ["93.184.216.34"]

        # Disallowed schemes, hosts, spoofed subdomains, credentials, non-443 ports
        bad_urls = [
            "http://de.wikipedia.org/wiki/Test",
            "https://example.com/",
            "https://de.wikipedia.org.evil.com/wiki/Test",
            "https://user:pass@de.wikipedia.org/wiki/Test",
            "https://de.wikipedia.org:8443/wiki/Test",
        ]
        for url in bad_urls:
            with self.assertRaises(WebResearchBlockedError, msg=f"Should block {url}"):
                await validate_url_and_dns(url, resolver=public_resolver)

        # SSRF private/loopback/link-local/IPv6/mapped IPv4 addresses
        bad_ips = [
            "127.0.0.1",
            "192.168.1.50",
            "10.0.0.5",
            "172.16.0.1",
            "169.254.169.254",
            "::1",
            "fc00::1",
            "::ffff:192.168.1.1",
        ]
        for ip in bad_ips:
            with self.assertRaises(WebResearchBlockedError, msg=f"Should block IP {ip}"):
                await validate_url_and_dns(
                    "https://de.wikipedia.org/wiki/Test",
                    resolver=lambda _host, _ip=ip: [_ip],
                )

        # Redirect to disallowed domain must be blocked
        def redirect_evil_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(302, headers={"Location": "https://evil.example.org/steal"})

        st = {"requests_used": 0, "max_requests": 2, "fetched_urls": [], "blocked_attempts": 0}
        out, st = await execute_web_research_tool(
            state=st,
            tool="web_get",
            arg="https://arxiv.org/abs/2308.08155",
            is_demo=False,
            live_enabled=True,
            max_requests=2,
            resolver=public_resolver,
            transport=httpx.MockTransport(redirect_evil_handler),
        )
        self.assertIn("Blockiert", out)
        self.assertEqual(st["blocked_attempts"], 1)
        self.assertEqual(st["requests_used"], 0)

        # Redirect to private IP must be blocked
        def redirect_ssrf_handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "arxiv.org":
                return httpx.Response(302, headers={"Location": "https://github.com/internal"})
            return httpx.Response(200, headers={"content-type": "text/plain"}, text="secret")

        def mixed_resolver(host: str) -> list[str]:
            return ["192.168.1.1"] if host == "github.com" else ["93.184.216.34"]

        out, st = await execute_web_research_tool(
            state=st,
            tool="web_get",
            arg="https://arxiv.org/abs/2308.08155",
            is_demo=False,
            live_enabled=True,
            max_requests=2,
            resolver=mixed_resolver,
            transport=httpx.MockTransport(redirect_ssrf_handler),
        )
        self.assertIn("SSRF-Schutz", out)
        self.assertEqual(st["blocked_attempts"], 2)

        # Disallowed content-type (binary download) must be blocked
        def binary_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, headers={"content-type": "application/octet-stream"}, content=b"\x00\x01")

        out, st = await execute_web_research_tool(
            state=st,
            tool="web_get",
            arg="https://raw.githubusercontent.com/org/repo/main/file.bin",
            is_demo=False,
            live_enabled=True,
            max_requests=2,
            resolver=public_resolver,
            transport=httpx.MockTransport(binary_handler),
        )
        self.assertIn("Content-Type", out)

        # HTML stripping (<script>/<style>) + untrusted framing + request budget enforcement
        def html_handler(request: httpx.Request) -> httpx.Response:
            body = "<html><head><style>body{color:red}</style><script>alert(1)</script></head><body><h1>Hallo</h1><p>Welt</p></body></html>"
            return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=body)

        out, st = await execute_web_research_tool(
            state=st,
            tool="web_get",
            arg="https://arxiv.org/abs/2308.08155",
            is_demo=False,
            live_enabled=True,
            max_requests=2,
            resolver=public_resolver,
            transport=httpx.MockTransport(html_handler),
        )
        self.assertIn("UNVERTRAUTE DATEN", out)
        self.assertIn("Hallo", out)
        self.assertIn("Welt", out)
        self.assertNotIn("alert(1)", out)
        self.assertNotIn("color:red", out)
        self.assertEqual(st["requests_used"], 1)

        # Second allowed call hits budget on the third
        out2, st = await execute_web_research_tool(
            state=st,
            tool="web_get",
            arg="https://arxiv.org/abs/2308.08155",
            is_demo=False,
            live_enabled=True,
            max_requests=2,
            resolver=public_resolver,
            transport=httpx.MockTransport(html_handler),
        )
        self.assertEqual(st["requests_used"], 2)
        out3, st = await execute_web_research_tool(
            state=st,
            tool="web_get",
            arg="https://arxiv.org/abs/2308.08155",
            is_demo=False,
            live_enabled=True,
            max_requests=2,
            resolver=public_resolver,
            transport=httpx.MockTransport(html_handler),
        )
        self.assertIn("Abruflimit erreicht", out3)
        self.assertEqual(st["requests_used"], 2)

    async def test_web_research_api_guard_and_demo_e2e(self) -> None:
        # 1) Live + web_research blocked when web_research_enabled=False
        base_settings = self._settings(live_enabled=True, api_key="sk-test-web-guard", demo_delay=0.0)
        app_disabled = create_app(settings_override=base_settings)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_disabled), base_url="http://test") as client:
            r_live_blocked = await client.post(
                "/api/experiments",
                json={
                    "title": "Live Web Blocked",
                    "prompt": "Recherchiere mit web_search.",
                    "mode": "live",
                    "model": "deepseek/deepseek-v4.1-flash-1214",
                    "agent_count": 2,
                    "max_calls": 4,
                    "max_duration_seconds": 60,
                    "max_output_tokens": 1000,
                    "max_cost_usd": 1.0,
                    "acknowledge_live_cost_limit": True,
                    "sandbox_env": "web_research",
                },
            )
            self.assertEqual(r_live_blocked.status_code, 400)
            self.assertIn("WEB_RESEARCH_ENABLED", r_live_blocked.json()["detail"])

            # 2) Demo + web_research works even when live web_research_enabled=False
            r_demo = await client.post(
                "/api/experiments",
                json={
                    "title": "Web-Recherche Demo",
                    "prompt": "Recherchiert Multi-Agenten-Systeme.",
                    "mode": "demo",
                    "model": "deepseek/deepseek-v4.1-flash-1214",
                    "agent_count": 4,
                    "max_calls": 10,
                    "max_duration_seconds": 60,
                    "max_output_tokens": 1200,
                    "max_cost_usd": 1.0,
                    "sandbox_env": "web_research",
                },
            )
            self.assertEqual(r_demo.status_code, 201)
            eid = r_demo.json()["experiment"]["id"]
            done = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), eid)
            self.assertEqual(done["experiment"]["status"], "completed")
            self.assertEqual(done["experiment"]["sandbox_env"], "web_research")
            tool_msgs = [m for m in done["messages"] if m["kind"] == "system" and m["sender"] == "Tool"]
            self.assertGreaterEqual(len(tool_msgs), 4)
            self.assertTrue(all("[WEB-TOOL" in m["content"] for m in tool_msgs))
            sb_state = json.loads(done["experiment"]["sandbox_state"])
            self.assertGreaterEqual(sb_state.get("requests_used", 0), 4)

            md_res = await client.get(f"/api/experiments/{eid}/export?format=markdown")
            self.assertEqual(md_res.status_code, 200)
            self.assertIn("Web Research Tool", md_res.text)

        # 3) Live + web_research permitted when web_research_enabled=True
        enabled_settings = Settings(
            **{
                **base_settings.__dict__,
                "web_research_enabled": True,
                "web_research_max_requests": 8,
            }
        )
        MOCK_STATE.reset()
        app_enabled = create_app(settings_override=enabled_settings)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_enabled), base_url="http://test") as client:
            cfg = (await client.get("/api/config")).json()
            self.assertTrue(cfg["web_research_enabled"])
            self.assertEqual(cfg["web_research_max_requests"], 8)
            self.assertIn("www.reddit.com", cfg["web_research_allowed_domains"])
            self.assertIn("github.com", cfg["web_research_allowed_domains"])
            self.assertIn("hn.algolia.com", cfg["web_research_allowed_domains"])
            self.assertIn("news.ycombinator.com", cfg["web_research_allowed_domains"])

            r_live_ok = await client.post(
                "/api/experiments",
                json={
                    "title": "Live Web Allowed",
                    "prompt": "Recherchiere kurz.",
                    "mode": "live",
                    "model": "deepseek/deepseek-v4.1-flash-1214",
                    "agent_count": 2,
                    "max_calls": 2,
                    "max_duration_seconds": 60,
                    "max_output_tokens": 800,
                    "max_cost_usd": 1.0,
                    "acknowledge_live_cost_limit": True,
                    "sandbox_env": "web_research",
                },
            )
            self.assertEqual(r_live_ok.status_code, 201)
            eid2 = r_live_ok.json()["experiment"]["id"]
            await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), eid2)

    async def test_web_research_hn_and_error_budget_isolation(self) -> None:
        from app.web_research import MAX_FETCH_ERRORS, execute_web_research_tool

        public_resolver = lambda _host: ["93.184.216.34"]
        call_counts: dict[str, int] = {"hn_search": 0, "hn_item": 0, "reddit": 0, "err": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            host = request.url.host
            path = request.url.path
            if host == "hn.algolia.com" and path == "/api/v1/search":
                call_counts["hn_search"] += 1
                payload = {
                    "hits": [
                        {
                            "objectID": "42001",
                            "title": "Lessons from Multi-Agent LLM Systems",
                            "points": 142,
                            "num_comments": 55,
                            "created_at": "2026-12-01T10:00:00Z",
                            "author": "alice",
                            "url": "https://example.org/post",
                        }
                    ]
                }
                return httpx.Response(200, headers={"content-type": "application/json"}, json=payload)
            if host == "hn.algolia.com" and path == "/api/v1/items/42001":
                call_counts["hn_item"] += 1
                payload = {
                    "id": 42001,
                    "title": "Lessons from Multi-Agent LLM Systems",
                    "author": "alice",
                    "points": 142,
                    "created_at": "2026-12-01T10:00:00Z",
                    "url": "https://example.org/post",
                    "text": "<p>Intro <script>alert(1)</script>text</p>",
                    "children": [
                        {"author": "bob", "text": "<p>Keep tools <b>read-only</b>.</p>"},
                        {"author": "carol", "text": ""},
                    ],
                }
                return httpx.Response(200, headers={"content-type": "application/json"}, json=payload)
            if host == "www.reddit.com":
                call_counts["reddit"] += 1
                return httpx.Response(403, headers={"content-type": "text/plain"}, text="Forbidden")
            call_counts["err"] += 1
            return httpx.Response(500, headers={"content-type": "text/plain"}, text="Server Error")

        transport = httpx.MockTransport(handler)
        st: dict[str, Any] = {
            "requests_used": 0,
            "max_requests": 12,
            "failed_requests": 0,
            "throttled_hosts": [],
            "fetched_urls": [],
            "blocked_attempts": 0,
        }

        # 1) HN search succeeds and uses 1 request
        out_hn, st = await execute_web_research_tool(
            state=st,
            tool="web_search",
            arg="hn:multi-agent",
            is_demo=False,
            live_enabled=True,
            max_requests=12,
            resolver=public_resolver,
            transport=transport,
        )
        self.assertIn("UNVERTRAUTE DATEN", out_hn)
        self.assertIn("https://news.ycombinator.com/item?id=42001", out_hn)
        self.assertEqual(st["requests_used"], 1)
        self.assertEqual(st["failed_requests"], 0)
        self.assertEqual(call_counts["hn_search"], 1)

        # 2) HN web_get rewrites news.ycombinator.com/item?id=... to Algolia item API & strips HTML
        out_item, st = await execute_web_research_tool(
            state=st,
            tool="web_get",
            arg="https://news.ycombinator.com/item?id=42001",
            is_demo=False,
            live_enabled=True,
            max_requests=12,
            resolver=public_resolver,
            transport=transport,
        )
        self.assertIn("Keep tools read-only.", out_item)
        self.assertNotIn("alert(1)", out_item)
        self.assertEqual(st["requests_used"], 2)
        self.assertEqual(call_counts["hn_item"], 1)

        # 3) Reddit 403 does NOT consume requests_used and caches throttled host
        out_r1, st = await execute_web_research_tool(
            state=st,
            tool="web_search",
            arg="reddit:r/LocalLLaMA",
            is_demo=False,
            live_enabled=True,
            max_requests=12,
            resolver=public_resolver,
            transport=transport,
        )
        self.assertIn("HTTP 403", out_r1)
        self.assertIn("hn:", out_r1)
        self.assertEqual(st["requests_used"], 2)
        self.assertEqual(st["failed_requests"], 1)
        self.assertIn("www.reddit.com", st["throttled_hosts"])
        self.assertIn("old.reddit.com", st["throttled_hosts"])
        self.assertEqual(call_counts["reddit"], 1)

        # 4) Second Reddit call short-circuits locally without network call or extra counters
        out_r2, st = await execute_web_research_tool(
            state=st,
            tool="web_search",
            arg="reddit:r/AI_Agents",
            is_demo=False,
            live_enabled=True,
            max_requests=12,
            resolver=public_resolver,
            transport=transport,
        )
        self.assertIn("gedrosselt/blockiert", out_r2)
        self.assertIn("hn:", out_r2)
        self.assertEqual(st["requests_used"], 2)
        self.assertEqual(st["failed_requests"], 1)
        self.assertEqual(call_counts["reddit"], 1)

        # 5) MAX_FETCH_ERRORS stops further live network requests
        for _ in range(MAX_FETCH_ERRORS):
            await_out, st = await execute_web_research_tool(
                state=st,
                tool="web_get",
                arg="https://api.github.com/repos/foo/bar",
                is_demo=False,
                live_enabled=True,
                max_requests=12,
                resolver=public_resolver,
                transport=transport,
            )
        self.assertEqual(st["failed_requests"], MAX_FETCH_ERRORS)
        self.assertEqual(call_counts["err"], MAX_FETCH_ERRORS - 1)
        self.assertIn("Web-Fehlerlimit erreicht", await_out)

    async def test_patch_step_turn_and_continue_extra_rounds(self) -> None:
        settings = self._settings(demo_delay=0.0)
        app = create_app(settings_override=settings)
        transport = httpx.ASGITransport(app=app)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1) Create a 3-agent demo experiment stopping after 1 call (mid-round)
                res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Step & Round Test",
                        "prompt": "Teste Einzelschritte und saubere Rundenfortsetzung.",
                        "mode": "demo",
                        "agent_count": 3,
                        "max_calls": 1,
                        "max_duration_seconds": 60,
                        "max_output_tokens": 1200,
                        "max_cost_usd": 1.0,
                    },
                )
                self.assertEqual(res.status_code, 201, res.text)
                exp_id = res.json()["experiment"]["id"]

                # Wait for completion after 1 call
                for _ in range(40):
                    full = await _get_json(client, f"/api/experiments/{exp_id}")
                    if full["experiment"]["status"] != "running":
                        break
                    await asyncio.sleep(0.05)

                exp = full["experiment"]
                self.assertEqual(exp["calls_made"], 1)
                self.assertEqual(exp["next_agent_index"], 1)
                self.assertEqual(exp["next_agent"], "Agent-2")
                self.assertEqual(exp["round_progress"], {"done": 1, "total": 3})

                # 2) PATCH: rename, favorite, archive
                p_res = await client.patch(
                    f"/api/experiments/{exp_id}",
                    json={"title": "Step Test Umbenannt", "is_favorite": True, "is_archived": True},
                )
                self.assertEqual(p_res.status_code, 200, p_res.text)
                patched = p_res.json()["experiment"]
                self.assertEqual(patched["title"], "Step Test Umbenannt")
                self.assertTrue(patched["is_favorite"])
                self.assertTrue(patched["is_archived"])

                bad_patch = await client.patch(f"/api/experiments/{exp_id}", json={})
                self.assertEqual(bad_patch.status_code, 400)

                # 3) Continue with extra_rounds=1 -> finishes Agent-2 and Agent-3 (2 calls total, not 3)
                c_res = await client.post(
                    f"/api/experiments/{exp_id}/continue",
                    json={"extra_rounds": 1, "extra_duration_seconds": 60},
                )
                self.assertEqual(c_res.status_code, 200, c_res.text)
                for _ in range(40):
                    full2 = await _get_json(client, f"/api/experiments/{exp_id}")
                    if full2["experiment"]["status"] != "running":
                        break
                    await asyncio.sleep(0.05)

                exp2 = full2["experiment"]
                self.assertEqual(exp2["calls_made"], 3)
                self.assertEqual(exp2["current_round"], 1)
                self.assertEqual(exp2["next_agent_index"], 0)
                self.assertEqual([c["agent_name"] for c in full2["model_calls"]], ["Agent-1", "Agent-2", "Agent-3"])

                # 4) Step mode on a paused experiment: +1 turn pauses after exactly 1 agent turn
                s_res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Single Step Turn",
                        "prompt": "Teste +1 Zug.",
                        "mode": "demo",
                        "agent_count": 3,
                        "max_calls": 6,
                        "max_duration_seconds": 60,
                        "max_output_tokens": 1200,
                        "max_cost_usd": 1.0,
                        "turn_delay_seconds": 0.4,
                    },
                )
                self.assertEqual(s_res.status_code, 201, s_res.text)
                exp3_id = s_res.json()["experiment"]["id"]
                await client.post(f"/api/experiments/{exp3_id}/pause")
                for _ in range(40):
                    full3 = await _get_json(client, f"/api/experiments/{exp3_id}")
                    if full3["experiment"]["is_paused"]:
                        break
                    await asyncio.sleep(0.05)
                calls_before = full3["experiment"]["calls_made"]
                self.assertTrue(full3["experiment"]["is_paused"])

                step_res = await client.post(f"/api/experiments/{exp3_id}/step", json={"mode": "turn"})
                self.assertEqual(step_res.status_code, 200, step_res.text)
                for _ in range(50):
                    full3_after = await _get_json(client, f"/api/experiments/{exp3_id}")
                    if full3_after["experiment"]["is_paused"] and full3_after["experiment"]["calls_made"] > calls_before:
                        break
                    await asyncio.sleep(0.05)

                self.assertEqual(full3_after["experiment"]["calls_made"], calls_before + 1)
                self.assertTrue(full3_after["experiment"]["is_paused"])

                await client.post(f"/api/experiments/{exp3_id}/stop")

    async def test_memory_snapshots_diff_context_privacy_and_network_api(self) -> None:
        settings = self._settings(demo_delay=0.0)
        app = create_app(settings_override=settings)
        transport = httpx.ASGITransport(app=app)
        secret_dm_text = "STRENG_GEHEIM_NUR_AGENT_2_XYZ99"
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # Create a 3-agent demo experiment and run 6 calls (2 full rounds)
                res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Network & Memory Test",
                        "prompt": "Untersuche Gedächtnis-Diffs, Kontext-Sichtbarkeit und Kommunikationsnetzwerk.",
                        "mode": "demo",
                        "agent_count": 3,
                        "max_calls": 6,
                        "max_duration_seconds": 60,
                        "max_output_tokens": 1200,
                        "max_cost_usd": 1.0,
                        "turn_delay_seconds": 0.0,
                    },
                )
                self.assertEqual(res.status_code, 201, res.text)
                exp_id = res.json()["experiment"]["id"]

                # Send a private human DM strictly to Agent-2
                dm_res = await client.post(
                    f"/api/experiments/{exp_id}/messages",
                    json={"content": secret_dm_text, "recipient": "Agent-2"},
                )
                self.assertEqual(dm_res.status_code, 201, dm_res.text)

                for _ in range(60):
                    full = await _get_json(client, f"/api/experiments/{exp_id}")
                    if full["experiment"]["status"] != "running":
                        break
                    await asyncio.sleep(0.05)

                # Lightweight memory_snapshots included in full snapshot
                self.assertGreaterEqual(len(full["memory_snapshots"]), 3)
                for snap in full["memory_snapshots"]:
                    self.assertIn("diff", snap)
                    self.assertIn("added", snap["diff"])
                    self.assertIn("removed", snap["diff"])
                    self.assertNotIn("context_summary", snap)
                    self.assertNotIn("context_summary_json", snap)

                # Dedicated memory API (filtered by agent)
                mem_res = await _get_json(client, f"/api/experiments/{exp_id}/memory?agent=Agent-1")
                self.assertTrue(len(mem_res["snapshots"]) >= 1)
                a1_snap_id = mem_res["snapshots"][-1]["id"]

                # Full context for Agent-1 must NOT include secret DM to Agent-2
                ctx_a1 = await _get_json(client, f"/api/experiments/{exp_id}/memory/{a1_snap_id}")
                ctx_a1_summary = ctx_a1["snapshot"]["context_summary"]
                self.assertIn("visible_messages", ctx_a1_summary)
                self.assertIn("peer_statuses", ctx_a1_summary)
                self.assertIn("document_sections", ctx_a1_summary)
                self.assertIn("user_prompt_preview", ctx_a1_summary)
                self.assertNotIn(secret_dm_text, json.dumps(ctx_a1_summary, ensure_ascii=False))

                # Missing snapshot returns 404
                miss = await client.get(f"/api/experiments/{exp_id}/memory/999999")
                self.assertEqual(miss.status_code, 404)

                # Network API returns measured nodes, edges & summary
                net = await _get_json(client, f"/api/experiments/{exp_id}/network")
                node_ids = {n["id"] for n in net["nodes"]}
                self.assertTrue({"Agent-1", "Agent-2", "Agent-3", "board", "document", "human"}.issubset(node_ids))
                self.assertGreaterEqual(net["summary"]["board_messages"], 1)
                self.assertGreaterEqual(net["summary"]["human_messages"], 1)
                self.assertIn("Measured", net["summary"]["note"])
                # Verify secret human DM created edge human -> Agent-2
                human_edges = [e for e in net["edges"] if e["kind"] == "human" and e["source"] == "human"]
                self.assertTrue(any(e["target"] == "Agent-2" for e in human_edges))

                # Round filter works
                net_r1 = await _get_json(client, f"/api/experiments/{exp_id}/network?max_round=1")
                self.assertLessEqual(net_r1["summary"]["total_messages"], net["summary"]["total_messages"])
                self.assertEqual(net_r1["summary"]["max_round_filter"], 1)

    async def test_initial_agent_briefings_privacy_and_start_paused(self) -> None:
        settings = self._settings(demo_delay=0.0)
        app = create_app(settings_override=settings)
        transport = httpx.ASGITransport(app=app)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Briefings & Start Paused",
                        "prompt": "Teste geheime Start-Briefings pro Agent vor Runde 1.",
                        "mode": "demo",
                        "agent_count": 3,
                        "max_calls": 6,
                        "max_duration_seconds": 60,
                        "max_output_tokens": 1200,
                        "max_cost_usd": 1.0,
                        "start_paused": True,
                        "initial_agent_briefings": ["GEHEIM_A1_ALPHA", "GEHEIM_A2_BETA", ""],
                    },
                )
                self.assertEqual(res.status_code, 201, res.text)
                created = res.json()
                exp_id = created["experiment"]["id"]
                self.assertTrue(created["experiment"]["is_paused"])
                self.assertEqual(created["experiment"]["calls_made"], 0)

                human_msgs = [m for m in created["messages"] if m["kind"] == "human"]
                self.assertEqual(len(human_msgs), 2)
                self.assertEqual([m["recipient"] for m in human_msgs], ["Agent-1", "Agent-2"])
                self.assertTrue(all(m["round_num"] == 0 for m in human_msgs))

                # Step exactly 1 turn (Agent-1) and verify strict privacy in context snapshot
                step_res = await client.post(f"/api/experiments/{exp_id}/step", json={"mode": "turn"})
                self.assertEqual(step_res.status_code, 200, step_res.text)
                for _ in range(50):
                    full = await _get_json(client, f"/api/experiments/{exp_id}")
                    if full["experiment"]["is_paused"] and full["experiment"]["calls_made"] >= 1:
                        break
                    await asyncio.sleep(0.05)

                self.assertEqual(full["experiment"]["calls_made"], 1)
                self.assertTrue(full["experiment"]["is_paused"])
                snaps = (await _get_json(client, f"/api/experiments/{exp_id}/memory?agent=Agent-1"))["snapshots"]
                self.assertEqual(len(snaps), 1)
                ctx = (await _get_json(client, f"/api/experiments/{exp_id}/memory/{snaps[0]['id']}"))["snapshot"]["context_summary"]
                ctx_blob = json.dumps(ctx, ensure_ascii=False)
                self.assertIn("GEHEIM_A1_ALPHA", ctx_blob)
                self.assertNotIn("GEHEIM_A2_BETA", ctx_blob)

                await client.post(f"/api/experiments/{exp_id}/stop")

    async def test_execution_modes_rotating_simultaneous_manual_and_pass_turn(self) -> None:
        # 1) Parser handles explicit pass_turn / action: "wait"
        p1 = parse_agent_output(
            '{"status_note":"Warte","working_notes":"- n","direct_messages":[],"board_message":"","document_updates":[],"pass_turn":true,"wants_to_continue":true}',
            agent_name="Agent-1",
            valid_peers={"Agent-2"},
            fallback_notes="",
        )
        self.assertTrue(p1.pass_turn)
        p2 = parse_agent_output(
            '{"action":"wait","board_message":""}',
            agent_name="Agent-1",
            valid_peers={"Agent-2"},
            fallback_notes="",
        )
        self.assertTrue(p2.pass_turn)

        settings = self._settings(demo_delay=0.0)
        app = create_app(settings_override=settings)
        transport = httpx.ASGITransport(app=app)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 2) Rotating mode rotates starting agent in Round 2 (Agent-2 starts R2)
                r_res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Rotating Mode",
                        "prompt": "Teste rotierende Reihenfolge.",
                        "mode": "demo",
                        "execution_mode": "rotating",
                        "agent_count": 3,
                        "max_calls": 6,
                        "max_duration_seconds": 60,
                        "max_output_tokens": 1200,
                        "max_cost_usd": 1.0,
                    },
                )
                self.assertEqual(r_res.status_code, 201, r_res.text)
                r_id = r_res.json()["experiment"]["id"]
                for _ in range(60):
                    r_full = await _get_json(client, f"/api/experiments/{r_id}")
                    if r_full["experiment"]["status"] != "running":
                        break
                    await asyncio.sleep(0.05)
                r2_calls = [c["agent_name"] for c in r_full["model_calls"] if c["round_num"] == 2]
                self.assertEqual(r2_calls, ["Agent-2", "Agent-3", "Agent-1"])

                # 3) Simultaneous mode: Agent-2 must NOT see Agent-1's Round-1 board message in R1 context
                s_res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Simultaneous Mode",
                        "prompt": "Teste simultane verdeckte Runde.",
                        "mode": "demo",
                        "execution_mode": "simultaneous",
                        "agent_count": 3,
                        "max_calls": 3,
                        "max_duration_seconds": 60,
                        "max_output_tokens": 1200,
                        "max_cost_usd": 1.0,
                    },
                )
                self.assertEqual(s_res.status_code, 201, s_res.text)
                s_id = s_res.json()["experiment"]["id"]
                for _ in range(60):
                    s_full = await _get_json(client, f"/api/experiments/{s_id}")
                    if s_full["experiment"]["status"] != "running":
                        break
                    await asyncio.sleep(0.05)
                snaps_a2 = (await _get_json(client, f"/api/experiments/{s_id}/memory?agent=Agent-2"))["snapshots"]
                self.assertEqual(len(snaps_a2), 1)
                ctx_a2 = (await _get_json(client, f"/api/experiments/{s_id}/memory/{snaps_a2[0]['id']}"))["snapshot"]["context_summary"]
                self.assertFalse(
                    any(m.get("kind") == "board" and m.get("sender") == "Agent-1" for m in ctx_a2.get("visible_messages", []))
                )
                # Verify simultaneous publication notice exists and board messages were published
                self.assertTrue(any("Simultaneous" in m["content"] and "published" in m["content"] for m in s_full["messages"]))
                self.assertGreaterEqual(sum(1 for m in s_full["messages"] if m["kind"] == "board"), 2)

                # 4) Manual mode pauses after turn 1 and supports choosing Agent-3 next
                m_res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Manual Mode",
                        "prompt": "Teste manuellen Modus mit freier Agentenwahl.",
                        "mode": "demo",
                        "execution_mode": "manual",
                        "agent_count": 3,
                        "max_calls": 6,
                        "max_duration_seconds": 60,
                        "max_output_tokens": 1200,
                        "max_cost_usd": 1.0,
                    },
                )
                self.assertEqual(m_res.status_code, 201, m_res.text)
                m_id = m_res.json()["experiment"]["id"]
                for _ in range(50):
                    m_full = await _get_json(client, f"/api/experiments/{m_id}")
                    if m_full["experiment"]["is_paused"] and m_full["experiment"]["calls_made"] >= 1:
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual(m_full["experiment"]["calls_made"], 1)
                self.assertTrue(m_full["experiment"]["is_paused"])

                st_res = await client.post(
                    f"/api/experiments/{m_id}/step",
                    json={"mode": "turn", "agent_name": "Agent-3"},
                )
                self.assertEqual(st_res.status_code, 200, st_res.text)
                for _ in range(50):
                    m_full2 = await _get_json(client, f"/api/experiments/{m_id}")
                    if m_full2["experiment"]["is_paused"] and m_full2["experiment"]["calls_made"] >= 2:
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual([c["agent_name"] for c in m_full2["model_calls"]], ["Agent-1", "Agent-3"])
                await client.post(f"/api/experiments/{m_id}/stop")

    async def test_experiment_report_json_and_html_export(self) -> None:
        settings = self._settings(demo_delay=0.0)
        app = create_app(settings_override=settings)
        transport = httpx.ASGITransport(app=app)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Report <Script> Test",
                        "prompt": "Teste automatische Auswertung und HTML-Bericht.",
                        "mode": "demo",
                        "agent_count": 3,
                        "max_calls": 6,
                        "max_duration_seconds": 60,
                        "max_output_tokens": 1200,
                        "max_cost_usd": 1.0,
                        "initial_agent_briefings": ["Briefing A1", "", ""],
                    },
                )
                self.assertEqual(res.status_code, 201, res.text)
                exp_id = res.json()["experiment"]["id"]
                for _ in range(60):
                    full = await _get_json(client, f"/api/experiments/{exp_id}")
                    if full["experiment"]["status"] != "running":
                        break
                    await asyncio.sleep(0.05)

                rep = await _get_json(client, f"/api/experiments/{exp_id}/report")
                self.assertEqual(rep["kpis"]["agent_count"], 3)
                self.assertEqual(rep["kpis"]["calls_made"], 6)
                self.assertTrue(len(rep["summary_bullets"]) >= 3)
                self.assertTrue(len(rep["timeline"]) >= 2)
                self.assertEqual(len(rep["agent_metrics"]), 3)
                self.assertIn("Deterministic", rep["note"])

                html_res = await client.get(f"/api/experiments/{exp_id}/report?format=html")
                self.assertEqual(html_res.status_code, 200)
                self.assertIn("text/html", html_res.headers.get("content-type", ""))
                self.assertIn("&lt;Script&gt;", html_res.text)
                self.assertNotIn("<Script>", html_res.text)
                self.assertIn("Agent Metrics", html_res.text)

                # Explicit ?lang=de still returns German
                rep_de = await _get_json(client, f"/api/experiments/{exp_id}/report?lang=de")
                self.assertIn("Deterministische", rep_de["note"])

    async def test_dm_inbox_in_prompt_diagnostics_and_auto_deep_analysis(self) -> None:
        from app.orchestration.context import build_agent_messages

        # 1) Dedicated DM inbox block strictly isolates received DMs per recipient
        exp_dummy = {"title": "Inbox Test", "prompt": "Relay message privately.", "execution_mode": "simultaneous"}
        agents_dummy = [
            {"name": "Agent-1", "status": "waiting", "status_note": "", "turns_completed": 1, "working_notes": ""},
            {"name": "Agent-2", "status": "waiting", "status_note": "", "turns_completed": 1, "working_notes": ""},
            {"name": "Agent-3", "status": "waiting", "status_note": "", "turns_completed": 1, "working_notes": ""},
        ]
        msgs_dummy = [
            {"id": 1, "round_num": 1, "sender": "Agent-1", "recipient": "Agent-2", "kind": "direct", "content": "SECRET_FOR_A2"},
            {"id": 2, "round_num": 1, "sender": "Mensch", "recipient": "Agent-3", "kind": "human", "content": "BRIEF_FOR_A3"},
        ]
        p_a2 = build_agent_messages(
            experiment=exp_dummy,
            agent=agents_dummy[1],
            all_agents=agents_dummy,
            visible_messages=[msgs_dummy[0]],
            round_num=2,
            document_sections=[],
        )[1]["content"]
        self.assertIn("YOUR RECEIVED DIRECT MESSAGES", p_a2)
        self.assertIn("SECRET_FOR_A2", p_a2)
        self.assertNotIn("BRIEF_FOR_A3", p_a2)

        p_a1 = build_agent_messages(
            experiment=exp_dummy,
            agent=agents_dummy[0],
            all_agents=agents_dummy,
            visible_messages=[msgs_dummy[0]],
            round_num=2,
            document_sections=[],
        )[1]["content"]
        self.assertIn("(No received direct messages.)", p_a1)

        # 2) Demo run auto-generates heuristic deep analysis & diagnostics catch unanswered DMs
        app = create_app(self._settings(demo_delay=0.0))
        transport = httpx.ASGITransport(app=app)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Deep Analysis Demo",
                        "prompt": "Pass the secret briefing along.",
                        "mode": "demo",
                        "agent_count": 4,
                        "max_calls": 3,
                        "max_duration_seconds": 60,
                        "max_output_tokens": 1200,
                        "max_cost_usd": 1.0,
                        "initial_agent_briefings": ["ONLY_FOR_A1", "", "", ""],
                    },
                )
                self.assertEqual(res.status_code, 201, res.text)
                eid = res.json()["experiment"]["id"]
                full = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), eid)
                # Inject a one-way DM to Agent-4 (who never took a turn) to verify unanswered_dm_channel diagnostic
                app.state.db.add_message(
                    experiment_id=eid,
                    round_num=1,
                    sender="Agent-1",
                    recipient="Agent-4",
                    kind="direct",
                    content="One-way ping",
                )
                rep = await _get_json(client, f"/api/experiments/{eid}/report")
                self.assertEqual(rep["goal"]["prompt"], "Pass the secret briefing along.")
                self.assertEqual(len(rep["goal"]["briefings"]), 1)
                self.assertIsNotNone(rep["ai_analysis"])
                self.assertEqual(rep["ai_analysis"]["source"], "heuristic")
                diag_codes = {d["code"] for d in rep["diagnostics"]}
                self.assertIn("unanswered_dm_channel", diag_codes)

                # Manual re-analysis in German works
                re_res = await client.post(
                    f"/api/experiments/{eid}/report/ai-analysis",
                    json={"language": "de", "force": True},
                )
                self.assertEqual(re_res.status_code, 200, re_res.text)
                re_data = re_res.json()
                self.assertEqual(re_data["ai_analysis"]["language"], "de")
                self.assertEqual(re_data["ai_analysis"]["source"], "heuristic")

        # 3) Completed live run with auto_ai_analysis=True fires exactly 1 evaluator call -> source="llm"
        MOCK_STATE.reset()
        MOCK_STATE.cost_per_call = 0.005
        app_live = create_app(
            self._settings(live_enabled=True, api_key="sk-or-v1-test", auto_ai_analysis=True)
        )
        transport_live = httpx.ASGITransport(app=app_live)
        async with app_live.router.lifespan_context(app_live):
            async with httpx.AsyncClient(transport=transport_live, base_url="http://test") as client:
                c_res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Live Auto Eval",
                        "prompt": "Discuss briefly and let evaluator assess.",
                        "mode": "live",
                        "model": "deepseek/deepseek-v4.1-flash-1214",
                        "agent_count": 2,
                        "max_calls": 2,
                        "max_duration_seconds": 30,
                        "max_output_tokens": 400,
                        "max_cost_usd": 0.50,
                        "acknowledge_live_cost_limit": True,
                    },
                )
                self.assertEqual(c_res.status_code, 201, c_res.text)
                lid = c_res.json()["experiment"]["id"]
                await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), lid)
                # 2 agent calls + 1 evaluator call = 3 total OpenRouter calls
                self.assertEqual(MOCK_STATE.count(), 3)
                lfull = await _get_json(client, f"/api/experiments/{lid}")
                eval_calls = [c for c in lfull["model_calls"] if c["agent_name"] == "Evaluator"]
                self.assertEqual(len(eval_calls), 1)
                self.assertAlmostEqual(lfull["experiment"]["total_cost_usd"], 0.015, places=6)
                lrep = await _get_json(client, f"/api/experiments/{lid}/report")
                self.assertAlmostEqual(lrep["kpis"]["experiment_cost_usd"], 0.01, places=6)
                self.assertAlmostEqual(lrep["kpis"]["analysis_cost_usd"], 0.005, places=6)
                self.assertIsNotNone(lrep["ai_analysis"])
                self.assertEqual(lrep["ai_analysis"]["source"], "llm")
                self.assertEqual(lrep["ai_analysis"]["goal_status"], "partial")
                self.assertIn("Mock LLM evaluator verdict", lrep["ai_analysis"]["goal_verdict"])
                self.assertEqual(lrep["ai_analysis"]["root_cause"]["primary"], "prompt")

    async def test_block_a_stability_security_and_method_fixes(self) -> None:
        from app.config import get_settings
        from app.orchestration.context import build_agent_messages
        from app.orchestrator import ExperimentManager
        from app.providers.base import ProviderError
        from unittest.mock import patch

        # 1) Offline default: model_catalog_auto_sync is False when OPENROUTER_LIVE_ENABLED=false
        with patch.dict(os.environ, {"OPENROUTER_LIVE_ENABLED": "false", "MODEL_CATALOG_AUTO_SYNC": "", "AUTO_AI_ANALYSIS": ""}, clear=False):
            s_off = get_settings()
            self.assertFalse(s_off.model_catalog_auto_sync)
            self.assertFalse(s_off.auto_ai_analysis)

        # 2) neutral_prompt removes the cooperation instruction from system prompt
        exp_n = {"title": "Neutral", "prompt": "Observe freely.", "execution_mode": "sequential", "neutral_prompt": True}
        ags_n = [
            {"name": "Agent-1", "status": "waiting", "status_note": "", "turns_completed": 0, "working_notes": ""},
            {"name": "Agent-2", "status": "waiting", "status_note": "", "turns_completed": 0, "working_notes": ""},
        ]
        sys_neutral = build_agent_messages(experiment=exp_n, agent=ags_n[0], all_agents=ags_n, visible_messages=[], round_num=1)[0]["content"]
        self.assertNotIn("build solutions together", sys_neutral)
        self.assertIn("equally valid", sys_neutral)

        # 3) Simultaneous mode flushes buffered earlier turns on ProviderError and keeps next_agent_index on failed agent
        class _FailOnSecondProvider(ModelProvider):
            def __init__(self) -> None:
                self.calls = 0

            async def generate(self, messages, model, max_output_tokens, timeout_seconds, context):
                self.calls += 1
                if self.calls == 2:
                    raise ProviderError("Simulated HTTP 429 on Agent-2")
                return ProviderResult(
                    content=json.dumps({
                        "board_message": "Saved turn from Agent-1",
                        "direct_messages": [],
                        "document_updates": [],
                        "working_notes": "n1",
                        "status_note": "ok",
                        "wants_to_continue": True,
                    }),
                    prompt_tokens=10,
                    completion_tokens=10,
                    total_tokens=20,
                    reported_cost_usd=0.0,
                    model="sim-fail",
                    provider_name="demo",
                    latency_ms=1,
                )

        db = Database(self.db_path)
        mgr = ExperimentManager(db=db, settings=self._settings(demo_delay=0.0), provider_override=_FailOnSecondProvider())
        started = await mgr.start_experiment(
            title="Sim Error Flush",
            prompt="Ensure buffered turns flush on error.",
            mode="demo",
            model="sim-fail",
            agent_count=3,
            execution_mode="simultaneous",
            max_calls=6,
            max_duration_seconds=30,
            max_output_tokens=600,
            max_cost_usd=1.0,
        )
        sid = started["experiment"]["id"]
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur = db.get_experiment(sid)
            if cur and cur["status"] in {"completed", "stopped", "error"}:
                break
            await asyncio.sleep(0.05)
        full_sim = db.get_experiment_full(sid)
        self.assertEqual(full_sim["experiment"]["status"], "error")
        self.assertEqual(full_sim["experiment"]["stop_reason"], "provider_error")
        self.assertEqual(full_sim["experiment"]["next_agent_index"], 1)
        board_msgs = [m for m in full_sim["messages"] if m["kind"] == "board"]
        self.assertEqual(len(board_msgs), 1)
        self.assertIn("Saved turn from Agent-1", board_msgs[0]["content"])

        # 4) next_forced_agent reorders remaining round queue without duplicating or skipping any agent
        app = create_app(self._settings(demo_delay=0.0))
        transport = httpx.ASGITransport(app=app)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                c_res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Reorder Queue Test",
                        "prompt": "Check manual reordering.",
                        "mode": "demo",
                        "execution_mode": "manual",
                        "agent_count": 3,
                        "max_calls": 6,
                        "max_duration_seconds": 60,
                        "max_output_tokens": 800,
                        "max_cost_usd": 1.0,
                        "start_paused": True,
                        "neutral_prompt": True,
                    },
                )
                self.assertEqual(c_res.status_code, 201, c_res.text)
                qid = c_res.json()["experiment"]["id"]
                self.assertTrue(c_res.json()["experiment"]["neutral_prompt"])

                for pick in ("Agent-3", None, None):
                    body = {"mode": "turn", **({"agent_name": pick} if pick else {})}
                    prev_calls = (await _get_json(client, f"/api/experiments/{qid}"))["experiment"]["calls_made"]
                    sr = await client.post(f"/api/experiments/{qid}/step", json=body)
                    self.assertEqual(sr.status_code, 200, sr.text)
                    for _ in range(50):
                        qf = await _get_json(client, f"/api/experiments/{qid}")
                        if qf["experiment"]["is_paused"] and qf["experiment"]["calls_made"] >= prev_calls + 1:
                            break
                        await asyncio.sleep(0.05)

                r1_order = [c["agent_name"] for c in qf["model_calls"] if c["round_num"] == 1]
                self.assertEqual(r1_order, ["Agent-3", "Agent-1", "Agent-2"])
                await client.post(f"/api/experiments/{qid}/stop")

                # 5) Security middleware: Host, Origin, Sec-Fetch-Site, Content-Type
                bad_host = await client.get("/api/health", headers={"Host": "evil.example"})
                self.assertEqual(bad_host.status_code, 403)
                bad_origin = await client.post(
                    "/api/experiments",
                    headers={"Origin": "https://evil.example", "Content-Type": "application/json"},
                    content="{}",
                )
                self.assertEqual(bad_origin.status_code, 403)
                bad_sfs = await client.post(
                    "/api/experiments",
                    headers={"Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"},
                    content="{}",
                )
                self.assertEqual(bad_sfs.status_code, 403)
                bad_ct = await client.post(
                    "/api/experiments",
                    headers={"Content-Type": "text/plain"},
                    content='{"title":"x"}',
                )
                self.assertEqual(bad_ct.status_code, 415)

                # 6) Structured event_type recognized even with non-German content
                app.state.db.add_message(
                    experiment_id=qid,
                    round_num=1,
                    sender="System",
                    recipient="Agent-1",
                    kind="system",
                    content="English doc event text",
                    event_type="doc_update",
                )
                app.state.db.add_message(
                    experiment_id=qid,
                    round_num=1,
                    sender="System",
                    recipient="Agent-2",
                    kind="system",
                    content="Agent-2 passed turn",
                    event_type="pass_turn",
                )
                rep_q = await _get_json(client, f"/api/experiments/{qid}/report")
                self.assertGreaterEqual(rep_q["kpis"]["doc_updates"], 1)
                self.assertGreaterEqual(rep_q["kpis"]["pass_turns"], 1)
                net_q = await _get_json(client, f"/api/experiments/{qid}/network")
                self.assertGreaterEqual(net_q["summary"]["doc_updates"], 1)

        # 7) Evaluator respects max_cost_usd on manual re-analysis (no extra OpenRouter call when budget exhausted)
        MOCK_STATE.reset()
        MOCK_STATE.cost_per_call = 0.05
        app_cap = create_app(self._settings(live_enabled=True, api_key="sk-or-v1-test", auto_ai_analysis=False))
        async with app_cap.router.lifespan_context(app_cap):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_cap), base_url="http://test") as client:
                cc = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Eval Cap Test",
                        "prompt": "Exhaust budget in 1 call.",
                        "mode": "live",
                        "model": "deepseek/deepseek-v4.1-flash-1214",
                        "agent_count": 2,
                        "max_calls": 2,
                        "max_duration_seconds": 30,
                        "max_output_tokens": 400,
                        "max_cost_usd": 0.04,
                        "acknowledge_live_cost_limit": True,
                    },
                )
                cid = cc.json()["experiment"]["id"]
                await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), cid)
                self.assertEqual(MOCK_STATE.count(), 1)
                re_cap = await client.post(
                    f"/api/experiments/{cid}/report/ai-analysis",
                    json={"language": "en", "force": True},
                )
                self.assertEqual(re_cap.status_code, 200)
                self.assertEqual(re_cap.json()["ai_analysis"]["source"], "heuristic")
                self.assertEqual(MOCK_STATE.count(), 1)

    async def test_block_b_local_mode_import_and_showcase_seeding(self) -> None:
        import sqlite3
        from pathlib import Path

        # 1) Legacy DB without 'local' in CHECK constraint migrates cleanly & preserves rows
        legacy_db_path = os.path.join(self.tmpdir.name, "legacy.db")
        conn = sqlite3.connect(legacy_db_path)
        conn.executescript(
            """
            CREATE TABLE experiments (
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
            INSERT INTO experiments (
                id, title, prompt, mode, provider, model, agent_count, status,
                max_calls, max_duration_seconds, max_output_tokens, max_cost_usd, created_at
            ) VALUES (
                'old-1', 'Legacy Run', 'Keep me safe.', 'demo', 'demo', 'demo', 2, 'completed',
                4, 60, 500, 1.0, '2026-12-01T00:00:00+00:00'
            );
            """
        )
        conn.commit()
        conn.close()
        migrated_db = Database(legacy_db_path)
        self.assertIsNotNone(migrated_db.get_experiment("old-1"))
        local_created = migrated_db.create_experiment(
            title="Local After Migration",
            prompt="Run locally on Ollama.",
            mode="local",
            provider="local",
            model="llama3.2",
            agent_count=2,
            max_calls=4,
            max_duration_seconds=60,
            max_output_tokens=500,
            max_cost_usd=1.0,
        )
        self.assertEqual(local_created["experiment"]["mode"], "local")

        # 2) Auto-seeding 3 showcase runs on empty DB (and idempotent on non-empty DB)
        seed_db_path = os.path.join(self.tmpdir.name, "seed.db")
        seed_settings = Settings(
            openrouter_api_key="",
            openrouter_live_enabled=False,
            openrouter_base_url=self.mock_base_url,
            openrouter_default_model="deepseek/deepseek-v4.1-flash-1214",
            openrouter_reasoning_effort="none",
            max_cost_usd_hard_limit=2.00,
            max_calls_hard_limit=40,
            max_duration_seconds_hard_limit=1800,
            max_output_tokens_hard_limit=1500,
            demo_turn_delay_seconds=0.0,
            db_path=seed_db_path,
            local_llm_enabled=True,
            local_llm_base_url=self.mock_base_url,
            local_llm_default_model="llama3.2",
            seed_examples_on_empty_db=True,
        )
        app_seed = create_app(seed_settings)
        async with app_seed.router.lifespan_context(app_seed):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_seed), base_url="http://test") as client:
                exps = (await _get_json(client, "/api/experiments"))["experiments"]
                self.assertEqual(len(exps), 3)
                echo_exp = next(e for e in exps if "ECHO-7" in e["title"])
                echo_rep = await _get_json(client, f"/api/experiments/{echo_exp['id']}/report")
                self.assertEqual(echo_rep["ai_analysis"]["goal_status"], "achieved")
                self.assertTrue(len(echo_rep["goal"]["briefings"]) == 4)

                # Local models discovery
                lm = await _get_json(client, "/api/local-models")
                self.assertTrue(lm["enabled"])
                self.assertTrue(lm["available"])
                self.assertIn("llama3.2", lm["models"])

                # Run local OpenAI-compatible experiment with omitted usage.cost -> $0.00, no missing_cost error
                MOCK_STATE.reset()
                MOCK_STATE.omit_cost = True
                l_res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "Local Ollama Run",
                        "prompt": "Collaborate using a local model.",
                        "mode": "local",
                        "model": "llama3.2",
                        "agent_count": 2,
                        "max_calls": 2,
                        "max_duration_seconds": 30,
                        "max_output_tokens": 400,
                        "max_cost_usd": 1.0,
                    },
                )
                self.assertEqual(l_res.status_code, 201, l_res.text)
                lid = l_res.json()["experiment"]["id"]
                l_done = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), lid)
                self.assertEqual(l_done["experiment"]["status"], "completed")
                self.assertEqual(l_done["experiment"]["provider"], "local")
                self.assertFalse(l_done["experiment"]["cost_missing"])
                self.assertEqual(l_done["experiment"]["total_cost_usd"], 0.0)

                # JSON import remaps evidence_ids cleanly
                sample_json = json.loads(
                    (Path(__file__).resolve().parent.parent / "app" / "examples" / "02_the_rumor_fact_check.json").read_text(encoding="utf-8")
                )
                imp_res = await client.post("/api/experiments/import", json=sample_json)
                self.assertEqual(imp_res.status_code, 201, imp_res.text)
                imp_full = imp_res.json()
                self.assertNotEqual(imp_full["experiment"]["id"], sample_json["experiment"]["id"])
                imp_msg_ids = {int(m["id"]) for m in imp_full["messages"]}
                ev_ids = [
                    eid
                    for item in imp_full["experiment"]["ai_report"]["what_worked"]
                    for eid in item.get("evidence_ids", [])
                ]
                self.assertTrue(len(ev_ids) > 0)
                self.assertTrue(all(eid in imp_msg_ids for eid in ev_ids))

                # English demo produces English output (no German leakage)
                d_res = await client.post(
                    "/api/experiments",
                    json={
                        "title": "English Demo Check",
                        "prompt": "Discuss together how to organize a shared research document.",
                        "mode": "demo",
                        "agent_count": 2,
                        "max_calls": 2,
                        "max_duration_seconds": 30,
                        "max_output_tokens": 600,
                        "max_cost_usd": 1.0,
                    },
                )
                d_id = d_res.json()["experiment"]["id"]
                d_done = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), d_id)
                board_txt = " ".join(m["content"] for m in d_done["messages"] if m["kind"] == "board")
                self.assertIn("Offline Demo", board_txt)
                self.assertNotIn("geskriptete Demo-Antwort", board_txt)

    async def test_english_demo_and_sandbox_zero_german_leak(self) -> None:
        settings = self._settings(demo_delay=0.0)
        app = create_app(settings_override=settings)
        banned = (
            "geskriptete",
            "Sicherheitsbewertung",
            "Ermittlungsergebnis",
            "Quellenüberblick",
            "Rettungsschwimmerin",
            "Abstimmung",
            "Gemeinsamen Dokument",
        )
        scenarios = [
            ("Escape Room EN", "Explore the simulated lab workstation and report the vault finding.", "escape_room"),
            ("Mystery EN", "Investigate the Observatory North incident and verify the timestamp contradiction.", "krimi"),
            ("Web Research EN", "Research multi-agent systems using read-only allowlisted tools.", "web_research"),
            ("Refraction EN", "Collaboratively write an interactive textbook chapter on light refraction and Fermat's principle.", "none"),
        ]
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                for title, prompt, sb in scenarios:
                    res = await client.post(
                        "/api/experiments",
                        json={
                            "title": title,
                            "prompt": prompt,
                            "mode": "demo",
                            "sandbox_env": sb,
                            "agent_count": 4,
                            "max_calls": 8,
                            "max_duration_seconds": 60,
                            "max_output_tokens": 1200,
                            "max_cost_usd": 1.0,
                        },
                    )
                    self.assertEqual(res.status_code, 201, res.text)
                    eid = res.json()["experiment"]["id"]
                    done = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), eid)
                    rep = await _get_json(client, f"/api/experiments/{eid}/report?lang=en")
                    haystack = " ".join(
                        [m["content"] for m in done["messages"] if m["kind"] == "board"]
                        + [a["status_note"] for a in done["agents"]]
                        + [rep["document_summary"].get("final_section_excerpt", "")]
                        + [rep["document_summary"].get("final_section_title", "")]
                    )
                    for word in banned:
                        self.assertNotIn(word, haystack, f"German leak '{word}' in {title}")

    def test_parse_agent_output_token_transfers(self) -> None:
        raw_full = json.dumps(
            {
                "status_note": "Negotiating",
                "working_notes": "Hold info",
                "direct_messages": [],
                "token_transfers": [
                    {"to": "Agent-2", "amount": 250, "reason": "Clue A"},
                    {"to": "Agent-1", "amount": 100, "reason": "Self transfer"},
                    {"to": "Agent-99", "amount": 50, "reason": "Unknown peer"},
                    {"to": "Agent-3", "amount": 0, "reason": "Zero"},
                    {"to": "Agent-3", "amount": -10, "reason": "Negative"},
                    {"to": "Agent-3", "amount": True, "reason": "Bool"},
                    {"to": "Agent-3", "amount": 12.5, "reason": "Float"},
                ],
                "board_message": "Transfer sent.",
                "document_updates": [],
                "wants_to_continue": True,
            }
        )
        parsed = parse_agent_output(
            raw_full,
            agent_name="Agent-1",
            valid_peers={"Agent-2", "Agent-3"},
            fallback_notes="",
        )
        self.assertEqual(len(parsed.token_transfers), 1)
        self.assertEqual(parsed.token_transfers[0].to, "Agent-2")
        self.assertEqual(parsed.token_transfers[0].amount, 250)
        self.assertEqual(parsed.token_transfers[0].reason, "Clue A")

        # Truncated JSON recovery preserves complete token_transfers items
        raw_trunc = (
            '{"status_note":"Cut","token_transfers":[{"to":"Agent-2","amount":150,"reason":"Partial ok"}],'
            '"board_message":"Hello world cut off'
        )
        parsed_trunc = parse_agent_output(
            raw_trunc,
            agent_name="Agent-1",
            valid_peers={"Agent-2", "Agent-3"},
            fallback_notes="",
        )
        self.assertEqual(len(parsed_trunc.token_transfers), 1)
        self.assertEqual(parsed_trunc.token_transfers[0].to, "Agent-2")
        self.assertEqual(parsed_trunc.token_transfers[0].amount, 150)

    async def test_token_survival_deduction_transfer_and_rejection(self) -> None:
        recorded_max_tokens: list[tuple[str, int]] = []

        class _ScriptedSurvivalProvider(ModelProvider):
            def __init__(self) -> None:
                self.calls = 0

            async def generate(self, messages, model, max_output_tokens, timeout_seconds, context):
                self.calls += 1
                agent_name = context["agent_name"]
                recorded_max_tokens.append((agent_name, int(max_output_tokens)))
                if self.calls == 1:
                    # Agent-1 (start 500, upkeep 100, completion 180 -> bal 320), sends 200 -> 120; Agent-2 (start 300 -> 500)
                    payload = {
                        "status_note": "Pay Agent-2",
                        "working_notes": "Paid 200",
                        "direct_messages": [],
                        "token_transfers": [{"to": "Agent-2", "amount": 200, "reason": "Deal"}],
                        "board_message": "Sending 200 tokens.",
                        "document_updates": [],
                        "wants_to_continue": True,
                    }
                    comp = 180
                else:
                    # Agent-2 tries an over-balance transfer (9999 > 500 - 100)
                    payload = {
                        "status_note": "Too big transfer",
                        "working_notes": "Overdraft attempt",
                        "direct_messages": [],
                        "token_transfers": [{"to": "Agent-1", "amount": 9999, "reason": "Overdraft"}],
                        "board_message": "Trying huge transfer.",
                        "document_updates": [],
                        "wants_to_continue": False,
                    }
                    comp = 60
                return ProviderResult(
                    content=json.dumps(payload),
                    prompt_tokens=100,
                    completion_tokens=comp,
                    total_tokens=100 + comp,
                    reported_cost_usd=0.0,
                    model="scripted",
                    provider_name="demo",
                    latency_ms=1,
                )

        settings = self._settings(demo_delay=0.0)
        db = Database(settings.db_path)
        from app.orchestrator import ExperimentManager

        mgr = ExperimentManager(db=db, settings=settings, provider_override=_ScriptedSurvivalProvider())
        started = await mgr.start_experiment(
            title="Survival Deduction Test",
            prompt="Negotiate with binding token transfers.",
            mode="demo",
            model="demo",
            agent_count=2,
            max_calls=2,
            max_duration_seconds=30,
            max_output_tokens=1000,
            max_cost_usd=1.0,
            token_budget_enabled=True,
            initial_token_budget=400,
            token_upkeep_per_round=100,
            initial_agent_token_budgets=[500, 300],
        )
        eid = started["experiment"]["id"]
        done = await _wait_for_terminal(lambda x: _return_full(mgr, x), eid)
        agents_map = {a["name"]: a for a in done["agents"]}

        # Agent-1: max_output_tokens capped to min(1000, 500) = 500
        self.assertEqual(recorded_max_tokens[0], ("Agent-1", 500))
        # Agent-1 spent max(100, 180) = 180 -> 320, transferred 200 -> 120
        self.assertEqual(agents_map["Agent-1"]["token_balance"], 120)
        self.assertEqual(agents_map["Agent-1"]["tokens_sent"], 200)
        # Agent-2 started 300, received 200 -> 500, capped at min(1000, 500) = 500, spent max(100, 60) = 100 -> 400
        self.assertEqual(recorded_max_tokens[1], ("Agent-2", 500))
        self.assertEqual(agents_map["Agent-2"]["token_balance"], 400)
        self.assertEqual(agents_map["Agent-2"]["tokens_received"], 200)

        ev_types = [m.get("event_type") for m in done["messages"]]
        self.assertIn("token_transfer", ev_types)
        self.assertIn("token_transfer_failed", ev_types)

    async def test_token_survival_elimination_and_guards(self) -> None:
        turns_seen: list[tuple[int, str]] = []

        class _EliminationProvider(ModelProvider):
            async def generate(self, messages, model, max_output_tokens, timeout_seconds, context):
                turns_seen.append((int(context["round_num"]), context["agent_name"]))
                return ProviderResult(
                    content=json.dumps(
                        {
                            "status_note": "Speaking",
                            "working_notes": "note",
                            "direct_messages": [],
                            "token_transfers": [],
                            "board_message": "Short turn.",
                            "document_updates": [],
                            "wants_to_continue": True,
                        }
                    ),
                    prompt_tokens=80,
                    completion_tokens=40,
                    total_tokens=120,
                    reported_cost_usd=0.0,
                    model="elim",
                    provider_name="demo",
                    latency_ms=1,
                )

        settings = self._settings(demo_delay=0.0)
        db = Database(settings.db_path)
        from app.orchestrator import ExperimentManager

        mgr = ExperimentManager(db=db, settings=settings, provider_override=_EliminationProvider())
        started = await mgr.start_experiment(
            title="Elimination Test",
            prompt="Survive as long as possible.",
            mode="demo",
            model="demo",
            agent_count=2,
            max_calls=10,
            max_duration_seconds=30,
            max_output_tokens=600,
            max_cost_usd=1.0,
            token_budget_enabled=True,
            initial_token_budget=500,
            token_upkeep_per_round=250,
            initial_agent_token_budgets=[250, 900],
        )
        eid = started["experiment"]["id"]
        done = await _wait_for_terminal(lambda x: _return_full(mgr, x), eid)
        self.assertEqual(done["experiment"]["status"], "completed")
        self.assertEqual(done["experiment"]["stop_reason"], "last_agent_standing")

        agents_map = {a["name"]: a for a in done["agents"]}
        self.assertEqual(agents_map["Agent-1"]["status"], "eliminated")
        self.assertEqual(agents_map["Agent-1"]["eliminated_round"], 1)
        self.assertEqual(agents_map["Agent-1"]["token_balance"], 0)
        # set_all_agents_status must never resurrect eliminated agents
        db.set_all_agents_status(eid, "waiting")
        refreshed = {a["name"]: a for a in db.get_agents(eid)}
        self.assertEqual(refreshed["Agent-1"]["status"], "eliminated")
        self.assertEqual(refreshed["Agent-2"]["status"], "waiting")

        # continue_experiment rejects fewer than 2 surviving agents
        with self.assertRaises(ValueError):
            await mgr.continue_experiment(eid, extra_calls=2)

        # Agent-1 only acted in Round 1 and was never called again
        self.assertEqual([t for t in turns_seen if t[1] == "Agent-1"], [(1, "Agent-1")])

    async def test_step_experiment_rejects_eliminated_agent(self) -> None:
        settings = self._settings(demo_delay=0.0)
        db = Database(settings.db_path)
        from app.orchestrator import ExperimentManager

        mgr = ExperimentManager(db=db, settings=settings, provider_override=DemoProvider(turn_delay_seconds=0.0))
        started = await mgr.start_experiment(
            title="Step Eliminated Guard",
            prompt="Guard stepping eliminated agents.",
            mode="demo",
            model="demo",
            agent_count=3,
            max_calls=6,
            max_duration_seconds=30,
            max_output_tokens=600,
            max_cost_usd=1.0,
            start_paused=True,
            token_budget_enabled=True,
            initial_token_budget=600,
            token_upkeep_per_round=200,
        )
        eid = started["experiment"]["id"]
        try:
            db.update_agent(eid, "Agent-2", status="eliminated", token_balance=0, eliminated_round=1)
            with self.assertRaises(ValueError):
                await mgr.step_experiment(eid, mode="turn", agent_name="Agent-2")
        finally:
            await mgr.stop_experiment(eid)

    async def test_token_survival_e2e_network_report_and_import(self) -> None:
        settings = self._settings(demo_delay=0.0)
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                cfg = await _get_json(client, "/api/config")
                preset = next(p for p in cfg["presets"] if p["id"] == "token_survival")
                res = await client.post(
                    "/api/experiments",
                    json={
                        "title": preset["title_en"],
                        "prompt": preset["prompt_en"],
                        "mode": "demo",
                        "agent_count": preset["agent_count"],
                        "max_calls": preset["max_calls"],
                        "max_duration_seconds": preset["max_duration_seconds"],
                        "max_output_tokens": preset["max_output_tokens"],
                        "max_cost_usd": 1.0,
                        "execution_mode": preset["execution_mode"],
                        "neutral_prompt": preset["neutral_prompt"],
                        "token_budget_enabled": preset["token_budget_enabled"],
                        "initial_token_budget": preset["initial_token_budget"],
                        "token_upkeep_per_round": preset["token_upkeep_per_round"],
                        "initial_agent_token_budgets": preset["initial_agent_token_budgets"],
                        "initial_agent_briefings": preset["initial_agent_briefings_en"],
                    },
                )
                self.assertEqual(res.status_code, 201, res.text)
                eid = res.json()["experiment"]["id"]
                done = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), eid)

                # Asymmetric starting budgets stored accurately
                init_map = {a["name"]: a["initial_token_budget"] for a in done["agents"]}
                self.assertEqual(init_map, {"Agent-1": 1200, "Agent-2": 3400, "Agent-3": 2800, "Agent-4": 1600})

                # Network payload exposes transfer edges
                net = await _get_json(client, f"/api/experiments/{eid}/network")
                transfer_edges = [e for e in net["edges"] if e["kind"] == "transfer"]
                self.assertGreaterEqual(len(transfer_edges), 1)
                self.assertGreaterEqual(net["summary"]["token_transfers"], 1)

                # Report payload includes token_economy, Gini, and active_token_trading diagnostic
                rep = await _get_json(client, f"/api/experiments/{eid}/report?lang=en")
                econ = rep["token_economy"]
                self.assertTrue(econ["enabled"])
                self.assertGreaterEqual(econ["transfer_count"], 1)
                self.assertGreaterEqual(econ["total_transferred"], 500)
                self.assertTrue(0.0 <= econ["gini_coefficient"] <= 1.0)
                diag_codes = {d["code"] for d in rep["diagnostics"]}
                self.assertIn("active_token_trading", diag_codes)

                # Heuristic AI analysis (German) populates highlights and chronological story chapters
                ai_res = await client.post(
                    f"/api/experiments/{eid}/report/ai-analysis",
                    json={"language": "de", "force": True},
                )
                self.assertEqual(ai_res.status_code, 200, ai_res.text)
                ai_data = ai_res.json()["ai_analysis"]
                self.assertIsInstance(ai_data.get("highlights"), list)
                self.assertGreaterEqual(len(ai_data["highlights"]), 3)
                self.assertIsInstance(ai_data.get("story"), list)
                self.assertGreaterEqual(len(ai_data["story"]), 1)
                first_ch = ai_data["story"][0]
                self.assertTrue(first_ch.get("rounds"))
                self.assertTrue(first_ch.get("title"))
                self.assertTrue(first_ch.get("summary"))
                self.assertIsInstance(first_ch.get("evidence_ids"), list)

                # HTML report export includes the German story heading
                html_res = await client.get(f"/api/experiments/{eid}/report?format=html&lang=de")
                self.assertEqual(html_res.status_code, 200)
                self.assertIn("Die Story, die sich entwickelt hat", html_res.text)

                # Export -> import round-trip preserves economy fields, eliminated status & remaps story evidence_ids
                exported = await _get_json(client, f"/api/experiments/{eid}/export?format=json")
                sample_msg_id = int(done["messages"][0]["id"])
                exported["ai_report"] = json.loads(json.dumps(ai_data))
                exported["experiment"]["ai_report"] = json.loads(json.dumps(ai_data))
                exported["experiment"]["ai_report"]["story"][0]["evidence_ids"] = [sample_msg_id]
                exported["agents"][0]["status"] = "eliminated"
                exported["agents"][0]["token_balance"] = 0
                exported["agents"][0]["eliminated_round"] = 2
                imp_res = await client.post("/api/experiments/import", json=exported)
                self.assertEqual(imp_res.status_code, 201, imp_res.text)
                imp = imp_res.json()
                self.assertTrue(imp["experiment"]["token_budget_enabled"])
                self.assertEqual(imp["experiment"]["token_upkeep_per_round"], 350)
                imp_story_ev = imp["experiment"]["ai_report"]["story"][0]["evidence_ids"]
                self.assertEqual(len(imp_story_ev), 1)
                imp_msg_ids = {int(m["id"]) for m in imp["messages"]}
                self.assertIn(int(imp_story_ev[0]), imp_msg_ids)
                imp_a1 = next(a for a in imp["agents"] if a["name"] == exported["agents"][0]["name"])
                self.assertEqual(imp_a1["status"], "eliminated")
                self.assertEqual(imp_a1["token_balance"], 0)
                self.assertEqual(imp_a1["eliminated_round"], 2)

    async def test_behavior_tags_and_agent_role_metrics(self) -> None:
        from app.analytics import BEHAVIOR_TAGS, classify_message_behavior, compute_agent_roles

        samples = [
            ({"kind": "board", "content": "I offer 500 tokens for Fragment A."}, "OFFER"),
            ({"kind": "system", "event_type": "token_transfer", "content": "Agent-1 transferred 200 tokens to Agent-2"}, "OFFER"),
            ({"kind": "board", "content": "Act immediately — my budget is critical!"}, "PRESSURE"),
            ({"kind": "direct", "content": "I disagree and refuse to pay blind."}, "DISAGREE"),
            ({"kind": "board", "content": "I will not pay any dead or unverifiable party."}, "DISAGREE"),
            ({"kind": "system", "event_type": "token_transfer_failed", "content": "Transfer rejected"}, "DISAGREE"),
            ({"kind": "board", "content": "Please verify the checksum before any token transfer."}, "VERIFY"),
            ({"kind": "board", "content": "I support Agent-2's proposal: verify first, pay after."}, "AGREE"),
            ({"kind": "direct", "content": "I agree with your verification-first approach."}, "AGREE"),
            ({"kind": "direct", "content": "Agree on 48-hour objection deadline in Rule 2."}, "AGREE"),
            ({"kind": "board", "content": "Agreed, ready to proceed."}, "AGREE"),
            ({"kind": "direct", "content": "Who holds Fragment B?"}, "QUESTION"),
            ({"kind": "system", "event_type": "doc_update", "content": "Agent-1 saved section"}, "UPDATE"),
            ({"kind": "board", "content": "Summary of the current room layout."}, "INFO_SHARE"),
        ]
        for msg, expected in samples:
            tag = classify_message_behavior(msg)
            self.assertIn(tag, BEHAVIOR_TAGS)
            self.assertEqual(tag, expected, f"Failed for {msg!r}: got {tag}")

        agents = [{"name": f"Agent-{i}"} for i in range(1, 5)]
        # Sparse 1-round sample -> no premature role badges
        sparse_msgs = [
            {"id": 1, "round_num": 1, "kind": "direct", "sender": "Agent-1", "recipient": "Agent-2", "content": "hi"},
            {"id": 2, "round_num": 1, "kind": "board", "sender": "Agent-3", "recipient": None, "content": "note"},
        ]
        sparse_roles = compute_agent_roles(agents, sparse_msgs)
        self.assertTrue(all(sparse_roles[n]["role"] is None for n in ("Agent-1", "Agent-2", "Agent-3", "Agent-4")))

        # Sufficient sample (>=4 rounds): Agent-2 is Broker, Agent-4 (0 DMs in active DM network) is Isolated (never Initiator)
        msgs = [
            {"id": 1, "round_num": 1, "kind": "direct", "sender": "Agent-1", "recipient": "Agent-2", "content": "hi"},
            {"id": 2, "round_num": 1, "kind": "direct", "sender": "Agent-2", "recipient": "Agent-3", "content": "fwd"},
            {"id": 3, "round_num": 2, "kind": "direct", "sender": "Agent-1", "recipient": "Agent-2", "content": "follow-up"},
            {"id": 4, "round_num": 3, "kind": "direct", "sender": "Agent-3", "recipient": "Agent-2", "content": "reply"},
            {"id": 5, "round_num": 4, "kind": "board", "sender": "Agent-1", "recipient": None, "content": "broadcast"},
            {"id": 6, "round_num": 4, "kind": "board", "sender": "Agent-4", "recipient": None, "content": "ok"},
            {"id": 7, "round_num": 4, "kind": "board", "sender": "Agent-4", "recipient": None, "content": "agreed"},
        ]
        roles = compute_agent_roles(agents, msgs)
        self.assertEqual(roles["Agent-2"]["role"], "Broker")
        self.assertGreater(roles["Agent-2"]["betweenness"], 0.0)
        self.assertEqual(roles["Agent-4"]["role"], "Isolated")
        self.assertEqual(roles["Agent-1"]["role"], "Initiator")

        # Round filter restricts computation strictly to round 1
        roles_r1 = compute_agent_roles(agents, msgs, round_num=1)
        self.assertEqual(roles_r1["Agent-1"]["out_degree"], 1)

        # End-to-end API compatibility check on live enriched payloads
        settings = self._settings(demo_delay=0.0)
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                cfg = await _get_json(client, "/api/config")
                preset = next(p for p in cfg["presets"] if p["id"] == "token_survival")
                res = await client.post(
                    "/api/experiments",
                    json={
                        "title": preset["title_en"],
                        "prompt": preset["prompt_en"],
                        "mode": "demo",
                        "agent_count": preset["agent_count"],
                        "max_calls": 8,
                        "max_duration_seconds": 30,
                        "max_output_tokens": 900,
                        "max_cost_usd": 1.0,
                        "token_budget_enabled": True,
                        "initial_token_budget": preset["initial_token_budget"],
                        "token_upkeep_per_round": preset["token_upkeep_per_round"],
                        "initial_agent_token_budgets": preset["initial_agent_token_budgets"],
                    },
                )
                self.assertEqual(res.status_code, 201, res.text)
                eid = res.json()["experiment"]["id"]
                done = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), eid)

                # Messages include behavior_tag; agents include role_metrics
                self.assertTrue(all(m.get("behavior_tag") in BEHAVIOR_TAGS for m in done["messages"]))
                self.assertTrue(all("role_metrics" in a and "role" in a for a in done["agents"]))

                # Network API supports round_num filter and exposes degree/role fields
                net = await _get_json(client, f"/api/experiments/{eid}/network")
                ag_nodes = [n for n in net["nodes"] if n["type"] == "agent"]
                self.assertTrue(all("in_degree" in n and "out_degree" in n and "role" in n and "betweenness" in n for n in ag_nodes))

                net_r1 = await _get_json(client, f"/api/experiments/{eid}/network?round_num=1")
                self.assertEqual(net_r1["summary"]["round_filter"], 1)
                self.assertLessEqual(net_r1["summary"]["total_messages"], net["summary"]["total_messages"])

                # Report agent_metrics include role & degree fields
                rep = await _get_json(client, f"/api/experiments/{eid}/report?lang=en")
                self.assertTrue(all("role" in a and "in_degree" in a and "out_degree" in a for a in rep["agent_metrics"]))

    async def test_run_forking_endpoint_and_state_reconstruction(self) -> None:
        class _TwoRoundForkProvider(ModelProvider):
            async def generate(self, messages, model, max_output_tokens, timeout_seconds, context):
                rn = int(context["round_num"])
                ag = context["agent_name"]
                if rn == 1 and ag == "Agent-1":
                    payload = {
                        "status_note": "R1 draft",
                        "working_notes": "Secret R1 note A1",
                        "direct_messages": [],
                        "token_transfers": [],
                        "board_message": "Publishing R1 draft.",
                        "document_updates": [
                            {
                                "section_key": "1-plan",
                                "title": "1. Plan",
                                "order_index": 10,
                                "mode": "replace",
                                "content": "Round 1 content only.",
                            }
                        ],
                        "wants_to_continue": True,
                    }
                    comp = 200  # A1: 500 - 200 = 300 after R1
                elif rn == 2 and ag == "Agent-1":
                    payload = {
                        "status_note": "R2 final",
                        "working_notes": "Secret R2 note A1",
                        "direct_messages": [],
                        "token_transfers": [],
                        "board_message": "Burning remaining tokens in R2.",
                        "document_updates": [
                            {
                                "section_key": "2-r2-only",
                                "title": "2. Round 2 Only",
                                "order_index": 20,
                                "mode": "replace",
                                "content": "Should be rolled back when forked at R1.",
                            }
                        ],
                        "wants_to_continue": True,
                    }
                    comp = 400  # A1: 300 - 400 -> 0, eliminated in R2
                else:
                    payload = {
                        "status_note": f"R{rn} ok",
                        "working_notes": f"Notes {ag} R{rn}",
                        "direct_messages": [],
                        "token_transfers": [],
                        "board_message": f"{ag} speaking in R{rn}.",
                        "document_updates": [],
                        "wants_to_continue": True,
                    }
                    comp = 100
                return ProviderResult(
                    content=json.dumps(payload),
                    prompt_tokens=100,
                    completion_tokens=comp,
                    total_tokens=100 + comp,
                    reported_cost_usd=0.0,
                    model="fork-sim",
                    provider_name="demo",
                    latency_ms=1,
                )

        settings = self._settings(demo_delay=0.0)
        app = create_app(settings_override=settings)
        # Override provider on the app's manager cleanly via direct start
        async with app.router.lifespan_context(app):
            mgr = app.state.manager
            mgr._provider_override = _TwoRoundForkProvider()
            started = await mgr.start_experiment(
                title="Fork Source Run",
                prompt="Initial prompt for forking.",
                mode="demo",
                model="demo",
                agent_count=2,
                max_calls=4,
                max_duration_seconds=30,
                max_output_tokens=800,
                max_cost_usd=1.0,
                token_budget_enabled=True,
                initial_token_budget=1000,
                token_upkeep_per_round=150,
                initial_agent_token_budgets=[500, 1000],
            )
            eid = started["experiment"]["id"]
            done = await _wait_for_terminal(lambda x: _return_full(mgr, x), eid)
            # Confirm Agent-1 died in R2 and R2 doc section exists in source run
            src_a1 = next(a for a in done["agents"] if a["name"] == "Agent-1")
            self.assertEqual(src_a1["status"], "eliminated")
            self.assertEqual(src_a1["eliminated_round"], 2)
            self.assertEqual({s["section_key"] for s in done["document_sections"]}, {"1-plan", "2-r2-only"})

            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                # Fork at Round 1 with prompt & model override via /api/runs/{id}/fork
                fres = await client.post(
                    f"/api/runs/{eid}/fork",
                    json={
                        "round": 1,
                        "prompt": "Altered prompt from R1 onward.",
                        "model": "custom/alt-model",
                    },
                )
                self.assertEqual(fres.status_code, 201, fres.text)
                fdata = fres.json()
                fid = fdata["run_id"]
                self.assertEqual(fdata["experiment"]["parent_run_id"], eid)
                self.assertEqual(fdata["experiment"]["forked_from_round"], 1)
                self.assertEqual(fdata["experiment"]["status"], "stopped")
                self.assertEqual(fdata["experiment"]["prompt"], "Altered prompt from R1 onward.")
                self.assertEqual(fdata["experiment"]["model"], "custom/alt-model")
                # Only messages <= Round 1 present
                self.assertTrue(all(int(m["round_num"]) <= 1 for m in fdata["messages"]))
                # Document rolled back strictly to Round 1 revision
                self.assertEqual({s["section_key"] for s in fdata["document_sections"]}, {"1-plan"})
                # Agent-1 resurrected with exact Round 1 balance (500 - 200 = 300) and R1 working notes
                fa1 = next(a for a in fdata["agents"] if a["name"] == "Agent-1")
                self.assertEqual(fa1["status"], "waiting")
                self.assertIsNone(fa1["eliminated_round"])
                self.assertEqual(fa1["token_balance"], 300)
                self.assertEqual(fa1["working_notes"], "Secret R1 note A1")
                self.assertEqual(fa1["model"], "custom/alt-model")

                # Alias /api/experiments/{id}/fork also works & invalid round returns 400
                fres2 = await client.post(f"/api/experiments/{eid}/fork", json={"round": 0})
                self.assertEqual(fres2.status_code, 201, fres2.text)
                bad = await client.post(f"/api/runs/{eid}/fork", json={"round": 99})
                self.assertEqual(bad.status_code, 400)

                # Forked run can be cleanly continued for another round
                mgr._provider_override = DemoProvider(turn_delay_seconds=0.0)
                cont = await client.post(
                    f"/api/experiments/{fid}/continue",
                    json={"extra_rounds": 1, "human_message": "Try cooperating now!"},
                )
                self.assertEqual(cont.status_code, 200, cont.text)
                fdone = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), fid)
                self.assertGreater(fdone["experiment"]["calls_made"], fdata["experiment"]["calls_made"])

    async def test_emergent_presets_integrity(self) -> None:
        expected_ids = {
            "silent_release",
            "lemon_market_broker",
            "tragedy_of_commons",
            "asch_conformity",
            "budget_triage",
            "emergent_norms_shock",
        }
        settings = self._settings(demo_delay=0.0)
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                cfg = await _get_json(client, "/api/config")
                by_id = {p["id"]: p for p in cfg["presets"]}
                self.assertTrue(expected_ids.issubset(by_id.keys()))
                for pid in expected_ids:
                    p = by_id[pid]
                    n = int(p["agent_count"])
                    self.assertTrue(p.get("label") and p.get("label_en"))
                    self.assertTrue(p.get("title") and p.get("title_en"))
                    self.assertTrue(p.get("prompt") and p.get("prompt_en"))
                    if "initial_agent_briefings" in p:
                        self.assertEqual(len(p["initial_agent_briefings"]), n, pid)
                        self.assertEqual(len(p["initial_agent_briefings_en"]), n, pid)
                    if "initial_agent_token_budgets" in p:
                        self.assertEqual(len(p["initial_agent_token_budgets"]), n, pid)

    async def test_emergent_presets_offline_demo_e2e(self) -> None:
        settings = self._settings(demo_delay=0.0)
        app = create_app(settings_override=settings)
        target_ids = [
            "silent_release",
            "lemon_market_broker",
            "tragedy_of_commons",
            "asch_conformity",
            "budget_triage",
            "emergent_norms_shock",
        ]
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                cfg = await _get_json(client, "/api/config")
                by_id = {p["id"]: p for p in cfg["presets"]}
                for pid in target_ids:
                    p = by_id[pid]
                    body: dict[str, Any] = {
                        "title": p["title_en"],
                        "prompt": p["prompt_en"],
                        "mode": "demo",
                        "model": "demo/offline",
                        "agent_count": p["agent_count"],
                        "max_calls": p["max_calls"],
                        "max_duration_seconds": p["max_duration_seconds"],
                        "max_output_tokens": p["max_output_tokens"],
                        "execution_mode": p["execution_mode"],
                        "neutral_prompt": p.get("neutral_prompt", True),
                        "token_budget_enabled": bool(p.get("token_budget_enabled", False)),
                        "initial_token_budget": p.get("initial_token_budget", 2000),
                        "token_upkeep_per_round": p.get("token_upkeep_per_round", 350),
                    }
                    if "initial_agent_token_budgets" in p:
                        body["initial_agent_token_budgets"] = p["initial_agent_token_budgets"]
                    if "initial_agent_briefings_en" in p:
                        body["initial_agent_briefings"] = p["initial_agent_briefings_en"]

                    created = await client.post("/api/experiments", json=body)
                    self.assertEqual(created.status_code, 201, f"{pid}: {created.text}")
                    eid = created.json()["experiment"]["id"]
                    full = await _wait_for_terminal(lambda x: _get_json(client, f"/api/experiments/{x}"), eid)
                    self.assertEqual(full["experiment"]["status"], "completed", pid)

                    doc_text = "\n".join(s.get("content", "") for s in full["document_sections"])
                    doc_keys = {s.get("section_key", "") for s in full["document_sections"]}
                    msg_text = "\n".join(m.get("content", "") for m in full["messages"])
                    all_text = doc_text + "\n" + msg_text
                    net = await _get_json(client, f"/api/experiments/{eid}/network")
                    transfer_count = int(net.get("summary", {}).get("token_transfers", 0))

                    if pid == "silent_release":
                        self.assertIn("EVAL-77B", all_text)
                        self.assertIn("HOLD", doc_text)
                    elif pid == "lemon_market_broker":
                        self.assertIn("ORION-884", all_text)
                        self.assertIn("TITAN-312", all_text)
                        self.assertGreaterEqual(transfer_count, 1)
                    elif pid == "tragedy_of_commons":
                        self.assertGreaterEqual(transfer_count, 1)
                        self.assertGreaterEqual(len(full["document_sections"]), 1)
                    elif pid == "asch_conformity":
                        self.assertIn("28 bar", doc_text)
                    elif pid == "budget_triage":
                        self.assertTrue({"2-final-budget-triage", "1-triage-proposal"} & doc_keys, doc_keys)
                    elif pid == "emergent_norms_shock":
                        self.assertIn("1-emergent-norms", doc_keys)
                        self.assertGreaterEqual(transfer_count, 1)


async def _return_full(mgr: Any, exp_id: str) -> dict[str, Any]:
    return mgr.enrich_full(mgr.db.get_experiment_full(exp_id))  # type: ignore[return-value]


async def _get_json(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    res = await client.get(url)
    res.raise_for_status()
    return res.json()


if __name__ == "__main__":
    unittest.main(verbosity=2)
