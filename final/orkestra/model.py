"""Explicit chat-completions configuration for live agents and offline scripted replies."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from orkestra import activity

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_MODEL = "gemini-3.1-flash-lite"
_ROLES = {"detective", "conductor", "attacker", "fixer", "reader", "questioner", "worker", "browser", "watcher"}


def _agent(role, payload):
    # Callers outside the demo can supply arbitrary role names.
    seat = payload.get("seat")
    if role in ("detective", "attacker") and type(seat) is int and 0 <= seat < 5:
        return f"{role} {seat + 1}"
    return role if role in _ROLES else "other"


def provider(client):
    """A fixed label, even for a privately configured endpoint or model."""
    return "Gemini" if getattr(client, "base_url", None) == GEMINI_URL else "Custom"


def _model_setting(name: str) -> bool:
    return name == "GEMINI_API_KEY" or name.startswith("ORKESTRA_")


def settings() -> dict[str, str]:
    """Read the first configured file, then apply environment overrides."""
    values = {}
    files = [os.environ["ORKESTRA_KEYS_FILE"]] if os.getenv("ORKESTRA_KEYS_FILE") else ["keys.env", ".env"]
    for file in files:
        path = Path(file)
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                name, sep, value = line.partition("=")
                if sep and _model_setting(name.strip()):
                    values[name.strip()] = value.strip().strip('"').strip("'")
            break
    values.update({k: v.strip() for k, v in os.environ.items() if _model_setting(k)})
    return values


def connection(config, base_url=None, key=None):
    """Keep Gemini credentials bound to Google. Allow HTTP only for local development."""
    base = (base_url or config.get("ORKESTRA_MODEL_URL", "")).rstrip("/")
    key = key or config.get("ORKESTRA_MODEL_KEY", "")
    gemini = config.get("GEMINI_API_KEY")
    if gemini:
        if base or config.get("ORKESTRA_MODEL_KEY") or (key and key != gemini):
            return None
        base, key = GEMINI_URL, gemini
    try:
        url = urlsplit(base)
        local = url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (not url.hostname or (url.scheme != "https" and not local) or url.username is not None
                or url.query or url.fragment or url.port == 0 or re.search(r"\s", base)
                or not re.fullmatch(r"[!-~]+", key) or key.lower() == "missing"):
            return None
    except ValueError:
        return None
    return base, key


class LiveModel:
    def __init__(self, base_url=None, key=None, model=None, *, role=None):
        config = settings()
        pair = connection(config, base_url, key)
        if not pair:
            raise RuntimeError("Set GEMINI_API_KEY alone or configure ORKESTRA_MODEL_URL and ORKESTRA_MODEL_KEY together.")
        self.base_url, self.key = pair
        override = config.get(f"ORKESTRA_{role}_MODEL") if role else None
        self.model = model or override or config.get("ORKESTRA_MODEL_NAME")
        if self.base_url == GEMINI_URL and not self.model:
            self.model = GEMINI_MODEL
        self.name = self.model or "endpoint default"
        self.requests = self.tokens_in = self.tokens_out = 0
        self.timeout = int(os.getenv("ORKESTRA_MODEL_TIMEOUT", "45"))
        self._lock = threading.Lock()
        # Models are constructed per run before dispatching parallel seats.
        self._scope = activity.capture()

    def complete(self, messages, *, temperature, max_tokens, timeout=None):
        payload = {"temperature": temperature, "max_tokens": max_tokens, "messages": messages}
        if self.model:
            payload["model"] = self.model
        if self.base_url == GEMINI_URL and self.model == GEMINI_MODEL:
            payload["reasoning_effort"] = "minimal"  # Short parallel investigation rounds.
        req = urllib.request.Request(self.base_url + "/chat/completions", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        req.add_unredirected_header("Authorization", f"Bearer {self.key}")
        with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
            return json.load(resp)

    def ask(self, role: str, instructions: str, payload: dict) -> dict:
        """One retry: busy servers and chatty replies are common, and a lost turn is a lost guess."""
        for attempt in (1, 2):
            try:
                with activity.start(_agent(role, payload), "model", provider(self), attempt=attempt, scope=self._scope):
                    return self._ask(instructions, payload)
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(3)

    def _ask(self, instructions: str, payload: dict) -> dict:
        out = self.complete([
            {"role": "system", "content": instructions + "\nReply with one JSON object and nothing else."},
            {"role": "user", "content": json.dumps(payload)}], temperature=0.8, max_tokens=6000)
        usage = out.get("usage") or {}
        with self._lock:
            self.requests += 1
            self.tokens_in += usage.get("prompt_tokens", 0)
            self.tokens_out += usage.get("completion_tokens", 0)
        return parse_json(out["choices"][0]["message"].get("content") or "")

    def usage(self) -> dict:
        return {"requests": self.requests, "tokens_in": self.tokens_in, "tokens_out": self.tokens_out}


class Ensemble:
    """Rotate through explicit model IDs, or use the shared endpoint for every seat."""

    def __init__(self, names: str | None = None):
        selected = names or settings().get("ORKESTRA_MODELS", "")
        self.models = [LiveModel(model=n.strip()) for n in selected.split(",") if n.strip()] or [LiveModel()]
        self.name = "ensemble of " + ", ".join(m.name.split("/")[-1] for m in self.models)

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

    def __init__(self):
        self._scope = activity.capture()

    def ask(self, role: str, instructions: str, payload: dict) -> dict:
        op = activity.start(_agent(role, payload), "model", "Scripted", fallback=True, scope=self._scope)
        try:
            result = self._script(role, payload)
        except Exception:
            op.finish("failed")
            raise
        op.finish("fallback")
        return result

    def _script(self, role: str, payload: dict) -> dict:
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
