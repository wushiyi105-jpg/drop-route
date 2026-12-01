"""Capture real settings-page evidence for Drop Route v0.1.3.

Usage:
    DROP_ROUTE_BASE=http://127.0.0.1:8151 DROP_ROUTE_SETTINGS=... \
      <python-with-playwright> scripts/capture_settings_v013.py

The server is expected to run against an isolated database and settings file.
The script only drives the browser and records what it sees; it does not import
the application or patch its state.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "assets" / "shots"
EVIDENCE = ROOT / "assets" / "evidence"
BASE = os.getenv("DROP_ROUTE_BASE", "http://127.0.0.1:8151")
SETTINGS_PATH = Path(os.environ["DROP_ROUTE_SETTINGS"])


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _metrics(page, name: str) -> dict[str, object]:
    return page.evaluate("""(name) => ({
        page: name,
        url: location.href,
        innerWidth: window.innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        bodyScrollWidth: document.body.scrollWidth,
        title: document.title,
    })""", name)


def _shot(page, name: str, metrics: list[dict[str, object]]) -> Path:
    path = SHOTS / name
    page.screenshot(path=str(path), full_page=True)
    metrics.append(_metrics(page, name))
    return path


def _submit(page, display_name: str, unit: str) -> dict[str, object]:
    responses: list[dict[str, object]] = []

    def record(response):
        if "/app/settings" in response.url:
            responses.append({"url": response.url, "status": response.status})

    page.on("response", record)
    page.fill("input[name='display_name']", display_name)
    page.fill("input[name='unit']", unit)
    with page.expect_navigation(wait_until="networkidle"):
        page.click("button[type='submit']")
    page.wait_for_load_state("networkidle")
    assert page.url.endswith("/app/settings?saved=1"), page.url
    assert "设置已保存。" in page.locator("body").inner_text()
    page.remove_listener("response", record)
    return {
        "post_status": next((r["status"] for r in responses if r["status"] == 303), None),
        "responses": list(responses),
        "url": page.url,
    }


def main() -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    metrics: list[dict[str, object]] = []
    shots: list[Path] = []
    checks: dict[str, bool] = {}
    evidence: dict[str, object] = {}

    with sync_playwright() as p:
        edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        chromium = Path(os.getenv("LOCALAPPDATA", "")) / "ms-playwright" / "chromium-1255" / "chrome-win64" / "chrome.exe"
        executable = os.getenv("CHROME_PATH") or str(edge if edge.exists() else chromium)
        browser = p.chromium.launch(executable_path=executable if Path(executable).exists() else None, headless=True)
        evidence["browser_version"] = browser.version
        evidence["executable"] = executable

        desktop = browser.new_context(viewport={"width": 1280, "height": 960}, device_scale_factor=1)
        page = desktop.new_page()
        page.goto(BASE + "/app/settings", wait_until="networkidle")
        shots.append(_shot(page, "16-settings-1280-initial.png", metrics))
        checks["desktop_initial_no_banner"] = "设置已保存。" not in page.locator("body").inner_text()

        desktop_submit = _submit(page, "夜班调度", "箱")
        evidence["desktop_submit"] = desktop_submit
        checks["desktop_post_303"] = desktop_submit["post_status"] == 303
        checks["desktop_saved_banner"] = "设置已保存。" in page.locator("body").inner_text()
        checks["desktop_saved_role_status"] = page.locator("[role='status']").count() > 0
        shots.append(_shot(page, "17-settings-1280-saved.png", metrics))

        page.goto(BASE + "/app/settings", wait_until="networkidle")
        checks["desktop_refresh_clears_banner"] = "设置已保存。" not in page.locator("body").inner_text()
        checks["desktop_refresh_keeps_values"] = (
            page.input_value("input[name='display_name']") == "夜班调度"
            and page.input_value("input[name='unit']") == "箱"
        )
        shots.append(_shot(page, "18-settings-1280-refreshed.png", metrics))
        desktop.close()

        mobile = browser.new_context(
            viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
        )
        phone = mobile.new_page()
        phone.goto(BASE + "/app/settings", wait_until="networkidle")
        mobile_submit = _submit(phone, "手机调度", "件")
        evidence["mobile_submit"] = mobile_submit
        checks["mobile_post_303"] = mobile_submit["post_status"] == 303
        checks["mobile_saved_banner"] = "设置已保存。" in phone.locator("body").inner_text()
        checks["mobile_saved_role_status"] = phone.locator("[role='status']").count() > 0
        shots.append(_shot(phone, "19-settings-390-saved.png", metrics))

        phone.goto(BASE + "/app/settings", wait_until="networkidle")
        checks["mobile_refresh_clears_banner"] = "设置已保存。" not in phone.locator("body").inner_text()
        checks["mobile_refresh_keeps_values"] = (
            phone.input_value("input[name='display_name']") == "手机调度"
            and phone.input_value("input[name='unit']") == "件"
        )
        shots.append(_shot(phone, "20-settings-390-refreshed.png", metrics))

        # The page must not require horizontal body scrolling at either width.
        checks["desktop_no_horizontal_overflow"] = all(
            m["scrollWidth"] == m["innerWidth"] for m in metrics if "1280" in str(m["page"])
        )
        checks["mobile_no_horizontal_overflow"] = all(
            m["scrollWidth"] == m["innerWidth"] for m in metrics if "390" in str(m["page"])
        )
        mobile.close()
        browser.close()

    settings = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    evidence["settings_file"] = {
        "path": str(SETTINGS_PATH),
        "display_name": settings.get("display_name"),
        "unit": settings.get("unit"),
        "schema_version": settings.get("schema_version"),
    }
    checks["settings_file_matches_mobile"] = (
        settings.get("display_name") == "手机调度" and settings.get("unit") == "件"
    )

    evidence["captured_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    evidence["base"] = BASE
    evidence["checks"] = checks
    evidence["metrics"] = metrics
    evidence["screenshots"] = [
        {
            "name": path.name,
            "bytes": path.stat().st_size,
            "sha256": _sha256(path),
        }
        for path in shots
    ]
    EVIDENCE.joinpath("drop-route-v0.1.3-settings-ui.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({"checks": checks, "screenshots": evidence["screenshots"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
