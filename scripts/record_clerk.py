"""Record a clerk paying one claim on the desk: one screenshot per action. Stand-in for a human's screen recording."""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

base, claim, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1100, "height": 720})
    shots = iter(range(1, 99))
    snap = lambda: page.screenshot(path=str(out / f"frame_{next(shots):02d}.jpg"), type="jpeg", quality=70)  # noqa: E731
    page.goto(base + "/"); snap()
    page.click(f"#open-{claim}"); snap()
    page.hover("#approval"); page.hover("#payee"); page.hover("#amount")
    page.hover("#issue-payment"); snap()
    page.click("#issue-payment"); snap()
    page.click("#back"); snap()
    b.close()
print(sorted(x.name for x in out.iterdir()))
