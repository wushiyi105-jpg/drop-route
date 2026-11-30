"""Capture real browser evidence for Drop Route against a running local server.

Usage:
    uv run python scripts/capture_ui.py

The Chromium binary is taken from CHROME_PATH, or Playwright's bundled path is
used when available. This script is evidence tooling; it is not imported by the
application.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "assets" / "shots"
BASE = os.getenv("DROP_ROUTE_BASE", "http://127.0.0.1:8000")
CHROME = os.getenv("CHROME_PATH") or str(
    Path(os.getenv("LOCALAPPDATA", "")) / "ms-playwright" / "chromium-1255" / "chrome-win64" / "chrome.exe"
)


def main() -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    metrics: list[dict[str, object]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME if Path(CHROME).exists() else None,
                                    headless=True, args=["--font-render-hinting=none"])
        desktop = browser.new_context(viewport={"width": 1280, "height": 960}, device_scale_factor=1)
        page = desktop.new_page()
        page.goto(BASE + "/", wait_until="networkidle")
        page.screenshot(path=str(SHOTS / "01-landing-1280.png"), full_page=True)
        metrics.append(_metrics(page, "landing-1280"))

        page.goto(BASE + "/app", wait_until="networkidle")
        page.screenshot(path=str(SHOTS / "02-workbench-1280.png"), full_page=True)
        metrics.append(_metrics(page, "workbench-1280"))

        page.goto(BASE + "/app/batches/B-001", wait_until="networkidle")
        page.screenshot(path=str(SHOTS / "03-batch-1280.png"), full_page=True)
        metrics.append(_metrics(page, "batch-1280"))

        page.goto(BASE + "/app/routes/R-003", wait_until="networkidle")
        page.screenshot(path=str(SHOTS / "04-route-1280.png"), full_page=True)
        metrics.append(_metrics(page, "route-1280"))

        page.goto(BASE + "/app/stops/S-003", wait_until="networkidle")
        page.screenshot(path=str(SHOTS / "05-stop-unassigned-1280.png"), full_page=True)

        page.goto(BASE + "/app/receipts", wait_until="networkidle")
        page.screenshot(path=str(SHOTS / "06-receipts-1280.png"), full_page=True)

        page.goto(BASE + "/app/exports", wait_until="networkidle")
        page.screenshot(path=str(SHOTS / "07-exports-1280.png"), full_page=True)

        page.goto(BASE + "/app/assistant", wait_until="networkidle")
        page.screenshot(path=str(SHOTS / "08-assistant-1280.png"), full_page=True)

        page.goto(BASE + "/app/settings/ai", wait_until="networkidle")
        page.screenshot(path=str(SHOTS / "09-settings-ai-1280.png"), full_page=True)

        page.goto(BASE + "/no-such-page", wait_until="networkidle")
        page.screenshot(path=str(SHOTS / "10-404-1280.png"), full_page=True)

        # Mobile and tablet layouts, captured before the conflict test mutates the seed.
        for width, height, name in [(768, 1024, "768"), (390, 844, "390"), (360, 800, "360")]:
            context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1)
            mobile = context.new_page()
            mobile.goto(BASE + "/app", wait_until="networkidle")
            mobile.screenshot(path=str(SHOTS / f"13-workbench-{name}.png"), full_page=True)
            metrics.append(_metrics(mobile, f"workbench-{name}"))
            mobile.goto(BASE + "/app/batches/B-001", wait_until="networkidle")
            mobile.screenshot(path=str(SHOTS / f"14-batch-{name}.png"), full_page=True)
            metrics.append(_metrics(mobile, f"batch-{name}"))
            mobile.goto(BASE + "/app/routes/R-003", wait_until="networkidle")
            mobile.screenshot(path=str(SHOTS / f"15-route-{name}.png"), full_page=True)
            metrics.append(_metrics(mobile, f"route-{name}"))
            context.close()

        # Real 409: the page keeps revision 3 while a separate request advances it to 4.
        page.goto(BASE + "/app/batches/B-001/stops/new", wait_until="networkidle")
        page.fill("input[name='name']", "冲突测试站")
        page.fill("input[name='address']", "测试路 1 号")
        page.fill("input[name='window_start']", "09:00")
        page.fill("input[name='window_end']", "10:00")
        page.fill("input[name='demand_kg']", "12")
        page.select_option("select[name='priority']", "high")
        assert page.input_value("input[name='base_revision']") == "3"
        page.request.post(BASE + "/app/batches/B-001/stops/new", form={
            "base_revision": "3", "name": "并发登记站", "address": "并发路 2 号",
            "window_start": "09:00", "window_end": "10:00", "demand_kg": "8", "priority": "mid",
        })
        page.click("button[type='submit']")
        page.wait_for_load_state("networkidle")
        assert "409" in page.title() or "版本" in page.content()
        page.screenshot(path=str(SHOTS / "11-409-1280.png"), full_page=True)
        browser.close()
    (ROOT / "assets" / "shots-metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")


def _metrics(page, name: str) -> dict[str, object]:
    return page.evaluate("""(name) => ({
        page: name,
        innerWidth: window.innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        bodyScrollWidth: document.body.scrollWidth,
        title: document.title,
    })""", name)


if __name__ == "__main__":
    main()
