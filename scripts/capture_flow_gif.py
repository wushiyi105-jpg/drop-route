"""Record the real mobile workbench flow as an animated GIF via CDP screencast."""
from __future__ import annotations

import base64
import io
import os
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = os.getenv("DROP_ROUTE_BASE", "http://127.0.0.1:8000")
CHROME = os.getenv("CHROME_PATH") or str(
    Path(os.getenv("LOCALAPPDATA", "")) / "ms-playwright" / "chromium-1255" / "chrome-win64" / "chrome.exe"
)


def main() -> None:
    frames: list[Image.Image] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True)
        context = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=1)
        page = context.new_page()
        session = context.new_cdp_session(page)

        def on_frame(event: dict) -> None:
            image = Image.open(io.BytesIO(base64.b64decode(event["data"]))).convert("RGB")
            if image.width != 390:
                ratio = 390 / image.width
                image = image.resize((390, round(image.height * ratio)), Image.Resampling.LANCZOS)
            frames.append(image)
            session.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})

        session.on("Page.screencastFrame", on_frame)
        session.send("Page.startScreencast", {"format": "jpeg", "quality": 62, "maxWidth": 390, "maxHeight": 844,
                                               "everyNthFrame": 1})
        page.goto(BASE + "/app", wait_until="networkidle")
        page.wait_for_timeout(1400)
        page.goto(BASE + "/app/batches", wait_until="networkidle")
        page.wait_for_timeout(1000)
        page.click("a[href='/app/batches/B-001']")
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(1100)
        page.goto(BASE + "/app/teams/T-01", wait_until="networkidle")
        page.wait_for_timeout(1400)
        session.send("Page.stopScreencast")
        context.close()
        browser.close()

    if not frames:
        raise SystemExit("screencast produced no frames")
    # Keep the motion readable while limiting the delivered GIF size.
    sampled = frames[:: max(1, len(frames) // 60)]
    palette = [frame.convert("P", palette=Image.Palette.ADAPTIVE, colors=128) for frame in sampled]
    palette[0].save(ROOT / "assets" / "demo.gif", save_all=True, append_images=palette[1:], duration=110,
                    loop=0, optimize=True, disposal=2)
    print(f"frames={len(frames)} sampled={len(sampled)} bytes={(ROOT / 'assets' / 'demo.gif').stat().st_size}")


if __name__ == "__main__":
    main()
