"""Record a clerk working three claims in Harbourline's payment system: one paid, two sent back.
A stand-in for a person's screen recording, used as the saved backup."""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

base, out = sys.argv[1], Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
for old in out.glob("*.jpg"):
    old.unlink()
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1180, "height": 720})
    n = iter(range(1, 99))
    snap = lambda: page.screenshot(path=str(out / f"frame_{next(n):02d}.jpg"), type="jpeg", quality=70)  # noqa: E731
    claims = page.goto(base + "/") and [a.inner_text() for a in page.query_selector_all("td a")][:3]
    snap()
    # 1: a claim that is ready. Check approval, check bank details, pay.
    page.click(f"#open-{claims[0]}"); page.click("#tab-approval"); snap()
    page.click("#tab-bank"); snap()
    page.fill("#reference", f"{claims[0]} settlement"); page.check("#confirm"); snap()
    page.click("#issue-payment"); snap()
    page.click("#back")
    # 2: not fully approved. Send it back.
    page.click(f"#open-{claims[1]}"); page.click("#tab-approval"); snap()
    page.select_option("#reason", "Not fully approved"); page.click("#send-back"); snap()
    page.click("#back")
    # 3: bank details in another name. Send it back.
    page.click(f"#open-{claims[2]}"); page.click("#tab-approval"); page.click("#tab-bank"); snap()
    page.select_option("#reason", "Bank details do not match the payee"); page.click("#send-back"); snap()
    page.click("#back"); snap()
    b.close()
print(sorted(x.name for x in out.iterdir()))
