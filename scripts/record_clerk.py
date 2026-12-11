"""Record a clerk paying one claim in Harbourline's payment system: one screenshot per action.
A stand-in for a person's screen recording, used as the saved backup."""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

base, claim, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
for old in out.glob("*.jpg"):
    old.unlink()
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1180, "height": 720})
    n = iter(range(1, 99))
    snap = lambda: page.screenshot(path=str(out / f"frame_{next(n):02d}.jpg"), type="jpeg", quality=70)  # noqa: E731
    page.goto(base + "/"); snap()
    page.click(f"#open-{claim}"); snap()
    page.click("#tab-approval"); snap()
    page.click("#tab-bank"); snap()
    page.select_option("#method", "Bank transfer"); page.fill("#reference", f"{claim} settlement"); snap()
    page.check("#confirm"); snap()
    page.click("#issue-payment"); snap()
    page.click("#back"); snap()
    b.close()
print(sorted(x.name for x in out.iterdir()))
