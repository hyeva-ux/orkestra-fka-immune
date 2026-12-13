"""Read-only project orientation. No network, file writes or credential output."""
from pathlib import Path
import argparse
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    proc = subprocess.run(["git", *args], cwd=ROOT, text=True, capture_output=True)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def stale_paths():
    for name in ("AGENTS.md", "TEAM.md", "README.md"):
        guide = ROOT / name
        if not guide.is_file():
            yield name
            continue
        text = guide.read_text(encoding="utf-8")
        links = re.findall(r'\]\(([^)#\s]+)(?:#[^)]*)?\)', text)
        literals = re.findall(r'`([\w./-]+\.(?:py|js|cjs|css|html|toml|yml|md|jsonl|txt))`', text)
        for ref in sorted(set(links + literals)):
            if "://" not in ref and not (ROOT / ref).exists():
                yield f"{name} references missing {ref}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="only validate documentation paths")
    args = parser.parse_args()
    errors = list(stale_paths())
    if errors:
        print("\n".join(errors), file=sys.stderr)
    if args.check:
        return int(bool(errors))
    if git("rev-parse", "--show-toplevel") == str(ROOT):
        print("Checkout and local edits\n" + git("status", "-sb"))
        print("\nRecent commits\n" + git("log", "-6", "--oneline", "--decorate"))
        print("\nRemote branches at last fetch\n" + (git("for-each-ref", "--sort=-committerdate",
              "--count=10", "--format=%(refname:short) %(objectname:short) %(subject)",
              "refs/remotes/origin/") or "No remote refs."))
        base = "origin/staging" if git("rev-parse", "--verify", "origin/staging") else "origin/main"
        if base == "origin/staging" and git("rev-parse", "--verify", "origin/main"):
            ahead = git("rev-list", "--count", "origin/main..origin/staging")
            print(f"\nStaging commits awaiting promotion to main: {ahead}")
        if git("rev-parse", "--verify", base):
            print(f"\nIncoming from {base}\n" + (git("log", "-6", "--oneline", "HEAD.." + base) or "None"))
            print("\nBranch changes\n" + (git("diff", "--name-status", base + "...HEAD") or "None"))
    else:
        print("Source export without Git history. Use the shared clone for branch information.")
    for folder in ("backend", "frontend/assets", "orkestra"):
        files = sorted(p.name for p in (ROOT / folder).glob("*") if p.suffix in {".js", ".py", ".css"})
        print(f"\n{folder}/  " + "  ".join(files))
    print("\nRun the tests for live status. Check active PRs and the remaining sprint time with your team.")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
