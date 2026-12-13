"""One private, opt-in WebRTC exchange for the fictional hold question."""
import json
import math
import os
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from . import runtime, work
from .check import lock
from .voice_context import VOICE_SCRIPTS

router = APIRouter(prefix="/api/realtime", tags=["clarification"])
# One shared presenter and one process, like the run board. Guarded by the run lock.
_next_attempt = 0.0
_LIMIT = 32768

# Never interpolate the job, model output, client question or other walkthrough data.
_SESSION = {
    "type": "realtime",
    "model": "gpt-realtime-2.1",
    "include": ["item.input_audio_transcription.logprobs"],
    "audio": {
        "input": {
            "transcription": {"model": "gpt-4o-mini-transcribe", "language": "en"},
            # A short yes or no can miss the speech detector. The client commits one bounded turn.
            "turn_detection": None,
        },
        "output": {"voice": "marin"},
    },
    "max_output_tokens": 384,
}


def _disabled_reason(request):
    if runtime.PREVIEW or "ORKESTRA_STAGING_WORKSPACE" in os.environ:
        return "preview"
    if not runtime.PRIVATE or not getattr(request.state, "demo_authenticated", False):
        return "unavailable"
    if os.getenv("ORKESTRA_REALTIME_ENABLED") != "1" or not os.getenv("OPENAI_API_KEY", "").strip():
        return "unconfigured"
    return None


def _question_reason(run):
    if not work.current_run({"run": run}) or work.flow["answer"] is not None:
        return "not_waiting"
    question = work.flow["question"]
    script = question.get("voice_context")
    if not isinstance(script, str) or script not in VOICE_SCRIPTS:
        return "unavailable"
    if question.get("voice_available") is not True:
        return "session_used"
    return None


@router.get("/available")
def available(request: Request, response: Response, run: int | None = None):
    response.headers["Cache-Control"] = "no-store"
    with lock:
        current = work.board["run"]
        reason = _disabled_reason(request) or _question_reason(current if run is None else run)
        blocked = {"available": False, "run": None, "voice_context": None}
        if reason:
            return {**blocked, "reason": reason}
        remaining = _next_attempt - time.monotonic()
        if remaining > 0:
            # A timer is safe only for the requested, still unused question.
            if run is None:
                return {**blocked, "reason": "unavailable"}
            return {**blocked, "reason": "cooldown", "retry_after_ms": math.ceil(min(60, remaining) * 1000)}
        return {"available": True, "run": current, "voice_context": work.flow["question"]["voice_context"]}


def _valid_sdp(value):
    if not isinstance(value, str) or len(value) > _LIMIT or not value.startswith("v=0\r\n"):
        return False
    media = [line.split(" ", 1)[0] for line in value.splitlines() if line.startswith("m=")]
    return sorted(media) == ["m=application", "m=audio"]


async def _offer(request: Request):
    if (_disabled_reason(request) or request.headers.get("origin") != "https://" + request.headers["host"]
            or request.headers.get("content-type") != "application/json"):
        raise HTTPException(403)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > _LIMIT:
            raise HTTPException(413)
        raw.extend(chunk)
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        raise HTTPException(400) from None
    if (not isinstance(body, dict) or set(body) != {"run", "consent", "sdp"}
            or body["consent"] is not True or not _valid_sdp(body["sdp"])):
        raise HTTPException(400)
    return body


@router.post("/session")
def session(body: dict = Depends(_offer)):
    global _next_attempt
    run = body["run"]
    with lock:
        if _question_reason(run):
            raise HTTPException(409)
        if time.monotonic() < _next_attempt:
            raise HTTPException(429)
        # Consume even on timeout. Release the lock before contacting the provider.
        question = work.flow["question"]
        script = question["voice_context"]
        question["voice_available"] = False
        _next_attempt = time.monotonic() + 60

    try:
        config = {**_SESSION, "instructions": (
            "Read the following English script verbatim once. No greeting, additions or answers. "
            "Stop speaking after the question.\n" + script)}
        result = httpx.post(
            "https://api.openai.com/v1/realtime/calls",
            headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"].strip()},
            files={"sdp": (None, body["sdp"], "application/sdp"),
                   "session": (None, json.dumps(config), "application/json")},
            timeout=8, follow_redirects=False, trust_env=False,
        )
        if not result.is_success or not _valid_sdp(result.text):
            raise HTTPException(502)
    except (httpx.HTTPError, ValueError, KeyError):
        raise HTTPException(502) from None

    with lock:
        if not work.current_run(body) or work.flow["question"] is not question or work.flow["answer"] is not None:
            raise HTTPException(409)
    return Response(result.text, media_type="application/sdp", headers={"Cache-Control": "no-store"})
