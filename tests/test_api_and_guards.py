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
    ParallelRoundStrategy,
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
            self.assertIn("## Gemeinsames Dokument", exp_md.text)
            self.assertIn("## Individuelle Arbeitsnotizen", exp_md.text)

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
        self.assertEqual(parsed3.status_note, "Beitrag als Freitext gesendet")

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
        self.assertIn("INHALTSVERZEICHNIS", formatted)
        self.assertIn('key="1-old"', formatted)
        self.assertIn('key="2-new"', formatted)
        self.assertIn("NEUESTER_VOLLTEXT_MARKER", formatted)
        self.assertIn("älterer Abschnitt", formatted)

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
            self.assertEqual(full["experiment"]["model"], "Mix (2 Modelle)")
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

        ctx = RunContext(
            experiment_id=eid,
            db=db,
            event_bus=EventBus(),
            provider=DemoProvider(0.0),
            guard=BudgetGuard(recovered, asyncio.Event(), time.monotonic()),
            stop_event=asyncio.Event(),
        )
        with self.assertRaises(NotImplementedError):
            await ParallelRoundStrategy().run(ctx)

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
        self.assertIn("GEHEIME DIREKTNACHRICHT", captured["Agent-2"])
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
            "192.168.178.65",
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
            return ["192.168.178.1"] if host == "github.com" else ["93.184.216.34"]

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
            self.assertIn("Web-Recherche-Tool", md_res.text)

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


async def _get_json(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    res = await client.get(url)
    res.raise_for_status()
    return res.json()


if __name__ == "__main__":
    unittest.main(verbosity=2)
