from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright


def run_demo_e2e(base_url: str) -> str:
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(accept_downloads=True, viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
        page.on("console", lambda msg: errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)

        page.goto(base_url, wait_until="networkidle")
        assert "Multi-Agenten-Labor" in page.title()
        assert "OFFLINE-DEMOMODUS" in page.locator("#mode-indicator").inner_text()
        assert page.locator("#mode-live").is_disabled(), "Live radio must be disabled in default offline mode"
        assert "Lichtbrechung" in page.locator("#exp-title").input_value()

        # Start demo experiment
        page.locator("#exp-calls").fill("16")
        page.locator("#btn-start").click()

        # Wait for running state and at least one direct message + working notes
        page.wait_for_selector(".msg-direct", timeout=20000)
        page.wait_for_function(
            """() => {
                const notes = Array.from(document.querySelectorAll('.agent-notes')).map(el => el.textContent.trim());
                return notes.some(t => t.length > 20 && !t.includes('noch keine Arbeitsnotizen'));
            }""",
            timeout=15000,
        )

        # Send human message via UI
        human_text = "Bitte Totalreflexion einfach erklaeren!"
        page.locator("#human-input").fill(human_text)
        page.locator("#btn-send-human").click()
        page.wait_for_function(
            """(txt) => Array.from(document.querySelectorAll('.msg-human .msg-body')).some(el => el.textContent.includes(txt))""",
            arg=human_text,
            timeout=10000,
        )

        # Wait for an agent to reference the human message
        page.wait_for_function(
            """(txt) => Array.from(document.querySelectorAll('.msg-item:not(.msg-human) .msg-body')).some(el => el.textContent.includes(txt))""",
            arg=human_text,
            timeout=20000,
        )

        # Test filters
        page.locator('.filter-btn[data-filter="direct"]').click()
        assert page.locator(".msg-direct").count() >= 1
        assert page.locator(".msg-human").count() == 0
        page.locator('.filter-btn[data-filter="human"]').click()
        assert page.locator(".msg-human").count() >= 1
        page.locator('.filter-btn[data-filter="all"]').click()

        # Stop via UI button
        page.locator("#btn-stop").click()
        page.wait_for_function(
            """() => document.querySelector('#active-status').textContent.includes('Gestoppt')""",
            timeout=15000,
        )

        # Capture desktop screenshot
        screenshot_path = Path("/work/ui-demo.png")
        page.screenshot(path=str(screenshot_path), full_page=True)

        # Test JSON & Markdown downloads
        with page.expect_download(timeout=10000) as dl_json:
            page.locator("#btn-export-json").click()
        json_path = Path(dl_json.value.path())
        exported = json.loads(json_path.read_text(encoding="utf-8"))
        exp_id = exported["experiment"]["id"]
        assert exported["experiment"]["status"] == "stopped"
        assert exported["experiment"]["mode"] == "demo"
        assert len(exported["messages"]) >= 3
        assert any(a["working_notes"] for a in exported["agents"])

        with page.expect_download(timeout=10000) as dl_md:
            page.locator("#btn-export-md").click()
        md_text = Path(dl_md.value.path()).read_text(encoding="utf-8")
        assert "# Lichtbrechung & Fermatsches Prinzip" in md_text
        assert "## Individuelle Arbeitsnotizen" in md_text

        browser.close()

    assert not errors, f"Browser errors found: {errors}"
    print(f"DEMO_E2E_OK exp_id={exp_id} calls={exported['experiment']['calls_made']} msgs={len(exported['messages'])}")
    return exp_id


def run_persistence_check(base_url: str, expected_title: str = "Lichtbrechung & Fermatsches Prinzip") -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.goto(base_url, wait_until="domcontentloaded")
        page.wait_for_selector(".history-item", timeout=10000)
        assert expected_title in page.locator("#history-list").inner_text()
        assert expected_title in page.locator("#active-title").inner_text()
        assert page.locator(".msg-item").count() >= 3
        assert page.locator(".agent-notes").first.inner_text().strip() != ""
        browser.close()
    print("PERSISTENCE_E2E_OK")


def run_mock_live_ui_checks(base_url: str, mock_control_url: str) -> None:
    import urllib.request

    def set_mock(cfg: dict) -> None:
        req = urllib.request.Request(
            mock_control_url,
            data=json.dumps(cfg).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=5).read()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(base_url, wait_until="networkidle")
        assert not page.locator("#mode-live").is_disabled(), "Live radio should be enabled in mock container"

        # Switch to live mode
        page.locator("#mode-live").check()
        assert "LIVE-MODUS" in page.locator("#mode-indicator").inner_text()

        # 1) Submit without acknowledgement -> must show error in UI
        page.locator("#btn-start").click()
        page.wait_for_function(
            """() => !document.querySelector('#form-error').classList.contains('hidden')""",
            timeout=5000,
        )
        assert "Kreditlimit" in page.locator("#form-error").inner_text()

        # 2) Cost limit reached ($0.03 per call, max $0.05 -> stops after 2 calls)
        set_mock({"status_code": 200, "cost_per_call": 0.03, "omit_cost": False})
        page.locator("#ack-live-cost").check()
        page.locator("#exp-title").fill("Mock Kostenlimit UI")
        page.locator("#exp-calls").fill("10")
        page.locator("#exp-cost").fill("0.05")
        page.locator("#btn-start").click()
        page.wait_for_function(
            """() => document.querySelector('#active-status').textContent.includes('Kostenschwelle erreicht')""",
            timeout=15000,
        )
        assert "$0.0600" in page.locator("#metric-cost").inner_text()
        assert "2 / 10" in page.locator("#metric-calls").inner_text()
        assert "metric-danger" in (page.locator("#metric-cost-box").get_attribute("class") or "")
        page.screenshot(path="/work/ui-mock-cost-limit.png", full_page=True)

        # 3) Missing cost report -> stops after 1 call with error
        set_mock({"status_code": 200, "cost_per_call": 0.01, "omit_cost": True})
        page.locator("#exp-title").fill("Mock Fehlende Kosten UI")
        page.locator("#exp-cost").fill("1.00")
        page.locator("#btn-start").click()
        page.wait_for_function(
            """() => document.querySelector('#active-status').textContent.includes('Kostenrückmeldung fehlte')""",
            timeout=15000,
        )
        assert "FEHLT" in page.locator("#metric-cost-limit").inner_text()
        assert "1 / 10" in page.locator("#metric-calls").inner_text()

        # 4) HTTP 500 -> stops after 1 call with zero retries
        set_mock({"status_code": 500, "cost_per_call": 0.01, "omit_cost": False})
        page.locator("#exp-title").fill("Mock HTTP 500 UI")
        page.locator("#btn-start").click()
        page.wait_for_function(
            """() => document.querySelector('#active-status').textContent.includes('Provider-Fehler')""",
            timeout=15000,
        )
        assert "HTTP 500" in page.locator("#active-alert").inner_text()
        assert "1 / 10" in page.locator("#metric-calls").inner_text()

        browser.close()
    print("MOCK_LIVE_UI_E2E_OK")


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "demo":
        run_demo_e2e(sys.argv[2])
    elif mode == "persist":
        run_persistence_check(sys.argv[2])
    elif mode == "mock":
        run_mock_live_ui_checks(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(f"Unknown mode: {mode}")
