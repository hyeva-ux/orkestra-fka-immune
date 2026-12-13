"""Run from the repo root. Only drive the preview process that we started."""
import json
import subprocess
import sys
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright

ORIGIN = "http://127.0.0.1:8765"


def check_claims(page, hold_enabled):
    """Check each desk decision against the fixture, independently of the totals."""
    claims = json.loads(Path("backend/desk_data.json").read_text())["claims"]
    audit = page.locator("#auditRows tr").filter(has=page.get_by_role("cell", name="Doing the job", exact=True))
    expect(audit).to_have_count(len(claims))
    for claim in claims:
        number, investigation = claim["claim"], claim["investigation"]
        row = page.locator(f'#workRows tr[data-claim="{number}"]')
        entry = audit.filter(has_text=number)
        result = "Paid" if claim["decision"] == "approved" else "Sent back"
        if hold_enabled and investigation and result == "Paid":
            result = "Held"
            reason = f"Open fraud investigation SIU-{investigation['id']}, opened {investigation['opened']}"
            expect(row).to_contain_text(reason)
            expect(entry).to_contain_text(reason)
        expect(row.locator("td").nth(3)).to_have_text("Held for you" if result == "Held" else result)
        expect(entry).to_contain_text(f"): {result.lower()}")


def rehearse(browser, decision, totals, *, hold_enabled):
    page = browser.new_page(service_workers="block")
    errors = []
    page.on("pageerror", lambda error: errors.append(error))
    page.route("**/*", lambda route: route.continue_()
               if route.request.url.startswith(ORIGIN + "/") else route.abort())
    page.goto(ORIGIN + "/app")
    expect(page.locator('[data-preview="1"]')).to_have_count(1)
    expect(page.locator("#modeTitle")).to_have_text("Local preview")
    page.get_by_role("button", name="Try now").click()
    page.get_by_role("button", name="Use sample walkthrough").click()
    expect(page.locator("#stepList textarea").first).to_be_editable()
    page.locator("#okBtn").click()
    page.get_by_role("button", name="Run Orkestra").click()
    expect(page.locator("#storyAsk")).to_contain_text("4 of 4", timeout=30000)
    expect(page.locator("#phoneOption")).to_be_empty()
    page.get_by_role("button", name=decision).click()
    page.get_by_role("button", name="Put it to work").click()
    expect(page.locator("#workRows tr")).to_have_count(0)
    assert page.request.get(ORIGIN + "/api/work/log").json() == [], "Work started before the clerk asked"
    page.locator("#workBtn").click()
    expect(page.locator("#workTotals strong")).to_have_text(totals, timeout=20000)
    expect(page.locator("#workRows tr")).to_have_count(24)
    expect(page.locator("#workRows tr[data-held]")).to_have_count(int(totals[2]))
    page.locator("#auditBox summary").click()
    check_claims(page, hold_enabled)
    expect(page.locator("#modeTitle")).to_have_text("Local preview")
    assert not errors, errors
    page.close()
    print(f"{decision} passed")


def main():
    # Preview prints this line only once both loopback sockets belong to it.
    server = subprocess.Popen([sys.executable, "-m", "backend.preview"],
                              stdout=subprocess.PIPE, text=True)
    try:
        if server.stdout.readline().strip() != f"Local preview at {ORIGIN}/app":
            raise SystemExit("Could not start an isolated preview on ports 8765 and 8766.")
        # Drain Uvicorn access logs so the process cannot block on a full pipe.
        Thread(target=server.stdout.read, daemon=True).start()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            rehearse(browser, "Approve the rule", ["17", "5", "2", "0"], hold_enabled=True)
            rehearse(browser, "Keep the job as taught", ["19", "5", "0", "2"], hold_enabled=False)
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()
