"""The language model behind the agents. One setting: swap the provider without touching the agents.

LiveModel talks to any OpenAI-compatible endpoint (Featherless by default). ScriptedModel is a
stand-in with canned replies: it proves the agents hand work to each other correctly, and proves
nothing about how well a real model plays each role.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request


class LiveModel:
    name = "live"

    def __init__(self, base_url: str | None = None, key: str | None = None, model: str | None = None):
        self.base_url = (base_url or os.getenv("IMMUNE_MODEL_URL", "https://api.featherless.ai/v1")).rstrip("/")
        self.key = key or os.getenv("IMMUNE_MODEL_KEY") or os.getenv("FEATHERLESS_API_KEY")
        self.model = model or os.getenv("IMMUNE_MODEL_NAME", "Qwen/Qwen3-32B")
        if not self.key:
            raise RuntimeError("no model key: set IMMUNE_MODEL_KEY (or FEATHERLESS_API_KEY) in .env")

    def ask(self, role: str, instructions: str, payload: dict) -> dict:
        body = json.dumps({"model": self.model, "temperature": 0.7, "messages": [
            {"role": "system", "content": instructions + "\nReply with one JSON object and nothing else."},
            {"role": "user", "content": json.dumps(payload)}]}).encode()
        req = urllib.request.Request(self.base_url + "/chat/completions", data=body, headers={
            "Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            text = json.load(resp)["choices"][0]["message"]["content"]
        return parse_json(text)


def parse_json(text: str) -> dict:
    """Models wrap JSON in prose or code fences. Take the first object that parses."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    for m in re.finditer(r"\{", text):
        depth = 0
        for i in range(m.start(), len(text)):
            depth += text[i] == "{"
            depth -= text[i] == "}"
            if depth == 0:
                try:
                    return json.loads(text[m.start():i + 1])
                except json.JSONDecodeError:
                    break
    raise ValueError("the model did not return JSON")


class ScriptedModel:
    """Canned replies, one list per role and round. For tests and for a demo with no network."""
    name = "scripted stand-in"

    DETECTIVES = [  # round 1: five different angles
        [{"path": ["Claim", "MedicalClinic"], "kind": "exists", "why": "maybe one clinic is behind them"},
         {"path": ["Claim", "SIUInvestigation"], "kind": "open", "start": "opened_date", "end": "closed_date",
          "why": "maybe an investigation was open when the money went out"},
         {"path": ["BankAccount", "Claimant"], "kind": "count", "min_count": 25,
          "why": "maybe many people share the receiving account"},
         {"path": ["Claim", "Complaint"], "kind": "exists", "why": "maybe a complaint came first"},
         {"path": ["Claim", "LawFirm"], "kind": "exists", "why": "maybe one law firm is behind them"}],
        # round 2: build on what scored best
        [{"path": ["BankAccount", "Claimant"], "kind": "count", "min_count": n, "why": f"try {n} sharers"}
         for n in (2, 3, 5, 8, 12)],
        [{"path": ["Claim", "SIUInvestigation"], "kind": "started", "start": "opened_date", "why": "any investigation"},
         {"path": ["Claim", "SIUInvestigation"], "kind": "exists", "why": "any investigation, ever"},
         {"path": ["BankAccount", "Claimant"], "kind": "count", "min_count": 6, "why": "try 6 sharers"},
         {"path": ["BankAccount", "Claimant"], "kind": "count", "min_count": 4, "why": "try 4 sharers"},
         {"path": ["Claim", "FraudReferral"], "kind": "exists", "why": "maybe someone referred it"}],
    ]
    ATTACKS = ["investigation opened the day before payment", "investigation closed the day before payment",
               "payment the day before the investigation opened", "claim never investigated",
               "second payment on a claim already paid once"]

    def ask(self, role: str, instructions: str, payload: dict) -> dict:
        if role == "detective":
            rnd = min(payload["round"], len(self.DETECTIVES)) - 1
            return self.DETECTIVES[rnd][payload["seat"] % 5]
        if role == "attacker":
            return {"attack": self.ATTACKS[payload["seat"] % 5], "seed": payload["round"] * 10 + payload["seat"]}
        if role == "watcher":
            return {"steps": payload["steps"]}
        if role == "questioner":
            return {"question": payload["draft"]}
        raise ValueError(f"no script for role {role!r}")
