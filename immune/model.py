"""The language model behind the agents. One setting: swap the provider without touching the agents.

LiveModel talks to any OpenAI-compatible endpoint (Featherless by default). ScriptedModel is a
stand-in with canned replies: it proves the agents hand work to each other correctly, and proves
nothing about how well a real model plays each role.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request


def _key_from_file() -> str | None:
    """Read the key from keys.env (KEY=value lines). The key is never printed or logged."""
    for path in (os.getenv("IMMUNE_KEYS_FILE"), "keys.env", ".env"):
        if path and os.path.exists(path):
            for line in open(path):
                name, _, value = line.partition("=")
                if name.strip() in ("FEATHERLESS_API_KEY", "IMMUNE_MODEL_KEY") and value.strip():
                    return value.strip().strip('"').strip("'")
    return None


class LiveModel:
    def __init__(self, base_url: str | None = None, key: str | None = None, model: str | None = None):
        self.base_url = (base_url or os.getenv("IMMUNE_MODEL_URL", "https://api.featherless.ai/v1")).rstrip("/")
        self.key = key or os.getenv("IMMUNE_MODEL_KEY") or os.getenv("FEATHERLESS_API_KEY") or _key_from_file()
        self.model = model or os.getenv("IMMUNE_MODEL_NAME", "Qwen/Qwen3.8-27B")
        self.name = self.model
        self.requests = self.tokens_in = self.tokens_out = 0
        self.timeout = int(os.getenv("IMMUNE_MODEL_TIMEOUT", "45"))
        self._lock = threading.Lock()
        if not self.key:
            raise RuntimeError("no model key: put FEATHERLESS_API_KEY=... in keys.env")

    def ask(self, role: str, instructions: str, payload: dict) -> dict:
        """One retry: busy servers and chatty replies are common, and a lost turn is a lost guess."""
        try:
            return self._ask(instructions, payload)
        except Exception:  # noqa: BLE001
            time.sleep(3)
            return self._ask(instructions, payload)

    def _ask(self, instructions: str, payload: dict) -> dict:
        body = json.dumps({"model": self.model, "temperature": 0.8, "max_tokens": 6000, "messages": [
            {"role": "system", "content": instructions + "\nReply with one JSON object and nothing else."},
            {"role": "user", "content": json.dumps(payload)}]}).encode()
        req = urllib.request.Request(self.base_url + "/chat/completions", data=body, headers={
            "Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            out = json.load(resp)
        usage = out.get("usage") or {}
        with self._lock:
            self.requests += 1
            self.tokens_in += usage.get("prompt_tokens", 0)
            self.tokens_out += usage.get("completion_tokens", 0)
        return parse_json(out["choices"][0]["message"].get("content") or "")

    def usage(self) -> dict:
        return {"requests": self.requests, "tokens_in": self.tokens_in, "tokens_out": self.tokens_out}


class Ensemble:
    """Different seats play different instruments: each seat gets its own model, so guesses differ and one slow
    or busy model cannot hold up the round. Names come from IMMUNE_MODELS (comma-separated) or the default mix."""
    DEFAULT = ("deepseek-ai/DeepSeek-V4.1-Flash,MiniMaxAI/MiniMax-M3.1-Flash,openai/gpt-oss-120b,"
               "Qwen/Qwen4-35B-A3B,zai-org/GLM-5.3-Flash")

    def __init__(self, names: str | None = None):
        self.models = [LiveModel(model=n.strip()) for n in (names or os.getenv("IMMUNE_MODELS", self.DEFAULT)).split(",")]
        self.name = "ensemble of " + ", ".join(m.model.split("/")[-1] for m in self.models)

    def seat(self, i: int) -> LiveModel:
        return self.models[i % len(self.models)]

    def ask(self, role: str, instructions: str, payload: dict) -> dict:
        return self.seat(int(payload.get("seat", 0))).ask(role, instructions, payload)

    def usage(self) -> dict:
        total = {"requests": 0, "tokens_in": 0, "tokens_out": 0}
        for m in self.models:
            for k, v in m.usage().items():
                total[k] += v
        return total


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
            menu = [{"story": "investigation opened the day before payment", "linked": [{"opened_days_before": 1, "ended_days_after": None}], "expect_held": True},
                    {"story": "investigation closed the day before payment", "linked": [{"opened_days_before": 40, "ended_days_after": -1}], "expect_held": False},
                    {"story": "still open, but the end date is stored as blank text", "linked": [{"opened_days_before": 10, "ended_days_after": None, "ended_blank": True}], "expect_held": True},
                    {"story": "payment the day before the investigation opened", "linked": [{"opened_days_before": -1, "ended_days_after": None}], "expect_held": False},
                    {"story": "one closed investigation and one still open", "linked": [{"opened_days_before": 90, "ended_days_after": -30}, {"opened_days_before": 5, "ended_days_after": None}], "expect_held": True}]
            return {"cases": [menu[payload["seat"] % 5]]}
        if role == "conductor":
            return {"next": "another_round", "hint": "", "why": "no clean guess yet"}
        if role == "reader":
            return {"same": [], "limits": []}
        if role == "fixer":
            return {"repairs": ["blank_end_is_open"], "why": "a blank end date means it never closed"}
        if role == "watcher":
            return {"steps": payload["steps"]}
        if role == "questioner":
            return {"question": payload["draft"]}
        raise ValueError(f"no script for role {role!r}")
