"""Open the deployed app in a real browser so Streamlit Community Cloud doesn't
put it to sleep (it sleeps after 12 hours without visitors), waking it if it
already is. Staying on the page also lets the app's own auto-refresh finish,
so the league data is fresh the next time someone opens it.

    python scripts/keep_awake.py https://your-app.streamlit.app/

Run on a schedule by .github/workflows/keep-awake.yml. Exits non-zero if the
app never shows up, so a failed run is visible in GitHub Actions.
"""
from __future__ import annotations

import os
import re
import sys
import time

from playwright.sync_api import sync_playwright

WAKE = re.compile(r"get this app back up|wake.*up", re.I)
LOADED_MARK = "Free agents"          # a nav button: the app has rendered
BUSY_MARK = "Pulling the latest"     # the app's auto-refresh is running


def frame_text(page) -> str:
    out = []
    for f in page.frames:
        try:
            out.append(f.locator("body").inner_text(timeout=2000))
        except Exception:
            pass
    return "\n".join(out)


def main(url: str, max_wait: int = 420) -> int:
    with sync_playwright() as p:
        exe = os.environ.get("CHROMIUM_PATH")   # optional: use an already-installed browser
        browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.goto(url, wait_until="domcontentloaded", timeout=120_000)
        page.wait_for_timeout(8000)
        btn = page.get_by_role("button", name=WAKE)
        if btn.count():
            print("App was asleep: waking it up")
            btn.first.click()
        start, loaded_at = time.time(), None
        while time.time() - start < max_wait:
            text = frame_text(page)
            if LOADED_MARK in text:
                loaded_at = loaded_at or time.time()
                if BUSY_MARK not in text and time.time() - loaded_at > 20:
                    print(f"App is up ({time.time() - start:.0f}s); data refresh finished or not needed")
                    browser.close()
                    return 0
            elif page.get_by_role("button", name=WAKE).count():
                page.get_by_role("button", name=WAKE).first.click()
            page.wait_for_timeout(5000)
        browser.close()
        if loaded_at:
            print("App is up, but its data refresh was still running when the visit ended")
            return 0
        print(f"App did not load within {max_wait}s", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
