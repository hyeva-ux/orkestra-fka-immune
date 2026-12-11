"""The watcher: turns a screen recording (a folder of frames) into the steps of a job.

    python -m immune.watcher <frames_dir> [--out procedures/learned.json]

It reports what the person did, and also what was on screen that they never opened. That second list
is where a copied job hides its gaps. Runs on any vision model behind the same switch as the other
agents (a Featherless model tonight; fal's vision models once that account has credit).
"""
from __future__ import annotations

import base64
import json
import os
import sys
import urllib.request
from pathlib import Path

from .model import _key_from_file, parse_json

INSTRUCTIONS = (
    "These are screenshots, in order, of a person doing one job in a company system. "
    "Work out the job and list the steps they took, one short imperative sentence each, in order. "
    "Name the job as a short verb phrase of at most six words, such as 'pay an approved claim'. "
    "Only include what the screenshots show. Then list the menu tabs or pages that are visible on screen "
    "but that the person never opened. "
    'Reply with one JSON object and nothing else: {"job": "...", "system": "...", "steps": ["..."], '
    '"visible_but_never_opened": ["..."], "decision_inputs": ["what the person looked at before the final action"]}')


def watch(frames_dir: str, model: str | None = None) -> dict:
    frames = sorted(Path(frames_dir).glob("*.jp*g")) + sorted(Path(frames_dir).glob("*.png"))
    if not frames:
        raise FileNotFoundError(f"no frames in {frames_dir}")
    model = model or os.getenv("IMMUNE_WATCHER_MODEL", "MiniMaxAI/MiniMax-M3.1-Flash")
    content = [{"type": "text", "text": INSTRUCTIONS}]
    for f in frames:
        kind = "png" if f.suffix == ".png" else "jpeg"
        content.append({"type": "image_url", "image_url": {
            "url": f"data:image/{kind};base64," + base64.b64encode(f.read_bytes()).decode()}})
    key = os.getenv("FEATHERLESS_API_KEY") or _key_from_file()
    body = json.dumps({"model": model, "max_tokens": 4000, "temperature": 0.2,
                       "messages": [{"role": "user", "content": content}]}).encode()
    req = urllib.request.Request(os.getenv("IMMUNE_MODEL_URL", "https://api.featherless.ai/v1") + "/chat/completions",
                                 data=body, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        out = json.load(resp)
    learned = parse_json(out["choices"][0]["message"].get("content") or "")
    learned.update(frames=len(frames), watched_by=model, usage=out.get("usage"))
    return learned


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    if not argv:
        print("usage: python -m immune.watcher <frames_dir> [--out file.json]")
        return 2
    learned = watch(argv[0])
    if "--out" in argv:
        Path(argv[argv.index("--out") + 1]).write_text(json.dumps(learned, indent=2))
    print(json.dumps(learned, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
