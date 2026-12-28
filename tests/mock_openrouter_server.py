from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

LOCK = threading.Lock()
CONFIG: dict[str, Any] = {
    "status_code": 200,
    "cost_per_call": 0.03,
    "omit_cost": False,
    "requests": 0,
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            body = {}

        if self.path == "/__control":
            with LOCK:
                for k in ("status_code", "cost_per_call", "omit_cost"):
                    if k in body:
                        CONFIG[k] = body[k]
                if body.get("reset_count", True):
                    CONFIG["requests"] = 0
                out = dict(CONFIG)
            data = json.dumps(out).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if not self.path.endswith("/chat/completions"):
            self.send_response(404)
            self.end_headers()
            return

        with LOCK:
            CONFIG["requests"] += 1
            idx = CONFIG["requests"]
            status_code = int(CONFIG["status_code"])
            cost_per_call = float(CONFIG["cost_per_call"])
            omit_cost = bool(CONFIG["omit_cost"])

        if status_code != 200:
            data = json.dumps({"error": {"message": f"Simulated HTTP {status_code}"}}).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        turn = {
            "board_message": f"Mock-Live-Beitrag #{idx}",
            "direct_messages": [],
            "working_notes": f"Mock-Notiz #{idx}",
            "status_note": f"Call #{idx} abgeschlossen",
            "wants_to_continue": True,
        }
        usage: dict[str, Any] = {
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "total_tokens": 150,
        }
        if not omit_cost:
            usage["cost"] = cost_per_call

        resp = {
            "id": f"mock-{idx}",
            "model": body.get("model", "mock/model"),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(turn)}}],
            "usage": usage,
        }
        data = json.dumps(resp).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/__stats":
            with LOCK:
                out = dict(CONFIG)
            data = json.dumps(out).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(404)
        self.end_headers()


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 9999), Handler).serve_forever()
