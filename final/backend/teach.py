"""Turn a walkthrough into approved steps, including optional fal transcription."""
import base64
import json
import os
import secrets
import tempfile
import urllib.request
from copy import deepcopy
from pathlib import Path

from fastapi import APIRouter
from orkestra import activity

from .check import CLAIMS_ADAPTER, lock as run_lock
from .runtime import board, flow, _key, saved_walkthrough
from orkestra.watcher import frame_offsets, usable_steps as _steps

try:
    import orkestra.planner as planner
except ModuleNotFoundError as exc:
    if exc.name != "orkestra.planner":
        raise
    planner = None

router = APIRouter(tags=["teach"])

_ear = None


def _fal(wav_b64: str) -> str | None:
    """Speech to text on fal (Whisper). Returns None when fal is not available, and the caller uses its own model."""
    from orkestra.reader import secret
    key = secret("FAL_KEY")
    if not key:
        activity.start("transcriber", "transcribe", "fal").finish("skipped")
        return None
    op = activity.start("transcriber", "transcribe", "fal")
    try:
        req = urllib.request.Request("https://fal.run/fal-ai/wizper", data=json.dumps({"audio_url": "data:audio/wav;base64," + wav_b64}).encode(),
                                     headers={"Authorization": "Key " + key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=90) as resp:
            text = (json.load(resp).get("text") or "").strip() or None
    except Exception:  # noqa: BLE001
        text = None
    op.finish("succeeded" if text else "failed")
    return text


def transcribe(wav_b64: str) -> tuple[str, str | None]:
    """Try fal when configured, then fall back to local Whisper."""
    global _ear
    heard = _fal(wav_b64)
    if heard:
        return heard, "fal"
    op = activity.start("transcriber", "transcribe", "Whisper", fallback=True)
    try:
        from faster_whisper import WhisperModel
        if _ear is None:
            _ear = WhisperModel(os.environ.get("ORKESTRA_EAR", "base.en"), device="cpu", compute_type="int8")
        import io, wave
        import numpy as np
        with wave.open(io.BytesIO(base64.b64decode(wav_b64))) as w:   # the browser sends 16 kHz mono 16-bit
            sound = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        parts, _ = _ear.transcribe(sound, vad_filter=True, beam_size=1)
        text = " ".join(p.text.strip() for p in parts).strip()
    except Exception:  # noqa: BLE001  no voice is better than no recording
        op.finish("failed")
        return "", None
    op.finish("fallback" if text else "failed")
    return text, "local Whisper"


_BUSY = "A check is running. Wait for it to finish before changing the walkthrough."
_STALE = "The walkthrough changed. Load the current walkthrough and try again."


def _begin_walkthrough():
    # A slow Watcher response cannot replace a newer recording, confirmation or run.
    with run_lock:
        if board["running"]:
            return None
        flow["pending_walkthrough"] = secrets.token_hex(12)
        return activity.prepare(flow["pending_walkthrough"])


def _finish_walkthrough(token):
    with run_lock:
        if flow.get("pending_walkthrough") == token:
            flow["pending_walkthrough"] = None
        activity.discard(token)


def _claim_groups(steps):
    """Remember only original opening indices, never discarded claim text."""
    groups = {}
    opening = None
    for index, text in enumerate(steps):
        action = planner.harbourline_action(text)
        if action == "queue":
            opening = None
        if action == "open_claim":
            opening = index
        if opening is not None:
            groups[index] = opening
        if action in ("pay", "send_back"):
            opening = None
    return groups


def _publish(learned, token, origin):
    steps = _steps(learned.get("steps"))
    if not steps:
        return {"ok": False, "error": "No usable steps were found. Try again or use the saved recording."}
    learned = {**learned, "steps": steps}
    if origin == "sample" or "step_details" not in learned:
        learned["step_details"] = [{"text": text} for text in steps]
    learned["walkthrough_id"] = token
    learned["origin"] = origin
    if not _steps([learned.get("job")]):
        learned["job"] = "the job"
    for key in ("rules_said", "visible_but_never_opened", "decision_inputs"):
        learned[key] = _steps(learned.get(key))
    groups = {}
    if origin in ("recording", "upload"):
        # Recognise the original clip once. A saved example match never authorises replay.
        strict = planner and planner.harbourline_target(learned)
        demo_match = getattr(planner, "harbourline_demo_target", None)
        demo = strict or (demo_match and demo_match(learned) is True)
        learned["target"] = CLAIMS_ADAPTER if strict else None
        learned["demo_target"] = CLAIMS_ADAPTER if demo else None
        if strict:
            groups = _claim_groups(steps)
    with run_lock:
        if board["running"] or flow.get("pending_walkthrough") != token:
            return {"ok": False, "error": _STALE}
        flow.update(learned=learned, step_indices=list(range(len(steps))), confirmed=False,
                    approval_id=None, execution_approval_id=None, review_frames=None, claim_groups=groups,
                    question=None, answer=None, pending_walkthrough=None)
        activity.publish(token)
    result = {"ok": True, "learned": deepcopy(learned)}
    if origin in ("recording", "upload"):
        result["target"] = learned["target"]
    return result


@router.post("/api/recording")
def api_recording(body: dict):
    """Frames from the browser's screen recording (JPEG data URLs). The watcher turns them into steps."""
    frames = body.get("frames")
    if not isinstance(frames, list) or not frames:
        return {"ok": False, "error": "No frames arrived. Record again, or use the saved recording."}
    if not _key():
        return {"ok": False, "error": "Live vision is not configured on this server. "
                                      "Use the saved recording for now."}
    offsets = frame_offsets(body.get("frame_timestamps_ms"), len(frames))
    if len(frames) > 14:
        keep = [round(i * (len(frames) - 1) / 13) for i in range(14)]
        frames = [frames[i] for i in keep]
        if offsets:
            offsets = [offsets[i] for i in keep]
    pending = _begin_walkthrough()
    if not pending:
        return {"ok": False, "error": _BUSY}
    try:
        with activity.bind(pending):
            return _analyse(body, frames, pending.walkthrough_id, offsets)
    finally:
        _finish_walkthrough(pending.walkthrough_id)


def _analyse(body, frames, token, offsets):
    try:
        from orkestra.watcher import TRANSCRIPT_LIMIT, watch
        with tempfile.TemporaryDirectory(prefix="recording-") as folder:
            for i, frame in enumerate(frames):
                if not isinstance(frame, str) or not frame.startswith("data:image/jpeg;base64,"):
                    raise ValueError("Invalid frame")
                data = base64.b64decode(frame.split(",", 1)[1], validate=True)
                if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
                    raise ValueError("Incomplete JPEG")
                (Path(folder) / f"frame_{i:02d}.jpg").write_bytes(data)
            narration = body.get("narration")
            narration = narration.strip() if isinstance(narration, str) else ""
            provider = "supplied transcript" if narration else None
            if not narration and body.get("audio"):
                narration, provider = transcribe(str(body["audio"]))
                narration = narration.strip()
                if not narration:
                    provider = None
            heard = body.get("heard")
            if not narration and isinstance(heard, str) and heard.strip():
                # Older live clients include a browser transcript as an audio fallback.
                narration, provider = heard.strip(), "the browser"
                activity.start("transcriber", "transcribe", "Browser", fallback=True).finish("fallback")
            learned = watch(folder, narration=narration, frame_timestamps_ms=offsets)
            learned["narration"] = narration[:TRANSCRIPT_LIMIT]
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "The watcher could not read the recording. Try again or use the saved recording."}
    # Before explicit origins, live microphone recordings also included "heard".
    upload = body.get("origin") == "upload" or ("origin" not in body and "audio" in body and "heard" not in body)
    source = "your uploaded video" if upload else "your recording"
    screens = "1 screen" if len(frames) == 1 else f"{len(frames)} screens"
    learned["source"] = f"{source}, {screens}"
    if narration:
        learned["source"] += " and a shortened transcript" if len(narration) > TRANSCRIPT_LIMIT else " and your narration"
    elif body.get("audio"):
        learned["source"] += " only (no transcript available)"
    learned["transcribed_by"] = provider
    if provider and provider != "supplied transcript":
        learned["source"] += f" (voice turned into text by {provider})"
    return _publish(learned, token, "upload" if upload else "recording")


@router.post("/api/saved-recording")
def api_saved_recording():
    pending = _begin_walkthrough()
    if not pending:
        return {"ok": False, "error": _BUSY}
    try:
        return _publish(saved_walkthrough(), pending.walkthrough_id, "sample")
    finally:
        _finish_walkthrough(pending.walkthrough_id)


def _confirmed_details(steps, indices, evidence):
    """Original indices survive retries. Manual rows have no associated frame."""
    if not isinstance(indices, list) or len(indices) != len(steps):
        return None
    available = set(evidence)
    details = []
    for index, text in zip(indices, steps):
        row = {"text": text}
        if index is not None:
            if type(index) is not int or index not in available:
                return None
            available.remove(index)
            if evidence[index] is not None:
                row["timestamp_ms"] = evidence[index]
        details.append(row)
    return details


def _execution(approved, indices, groups):
    if not planner or approved.get("target") != CLAIMS_ADAPTER:
        return {"supported": False, "adapter": None,
                "reason": "Only a recognised Harbourline Payments recording can run on this desk."}
    plan = planner.harbourline_plan(approved)
    if not plan["eligible"]:
        return {"supported": False, "adapter": None, "reason": plan["reason"]}
    # Manual edits can refine a claim, but cannot splice a different claim's rows into it.
    opening = None
    for row in plan["actions"]:
        index, action = row["index"], row["action"]
        source = indices[index]
        if action == "queue":
            continue
        if action == "open_claim":
            opening = source
        if opening is None or (source is not None and groups.get(source) != opening):
            return {"supported": False, "adapter": None,
                    "reason": f"Step {index + 1} needs its own recorded claim opening. Select the matching claim steps."}
    return {"supported": True, "adapter": CLAIMS_ADAPTER, "reason": plan["reason"]}


@router.post("/api/confirm-steps")
def api_confirm_steps(body: dict):
    """The expert approves (and may correct) the steps before any agent builds on them."""
    steps = _steps(body.get("steps"))
    supplied = body.get("learned")
    with run_lock:
        learned = flow.get("learned")
        # Never reconstruct origin or observations from client data after a restart.
        if isinstance(supplied, dict) and (not learned or supplied.get("walkthrough_id") != learned.get("walkthrough_id")):
            return {"ok": False, "error": _STALE}
        if not steps or not learned:
            return {"ok": False, "error": "There are no steps to approve yet."}
        if board.get("sample_for") and board["sample_for"] == learned.get("walkthrough_id"):
            return {"ok": False, "error": _STALE}
        recorded = learned.get("origin") in ("recording", "upload")
        if flow.get("pending_walkthrough") or (recorded and "target" in learned and not isinstance(supplied, dict)):
            return {"ok": False, "error": _STALE}
        prior = flow.get("step_indices", list(range(len(learned["steps"]))))
        if "step_indices" in body:
            indices = body["step_indices"]
        else:
            # Older clients cannot identify an edited, removed or reordered row.
            indices = prior if steps == learned["steps"] else [None] * len(steps)
        evidence = flow.get("review_frames")
        if evidence is None:
            rows = learned.get("step_details", [{}] * len(prior))
            evidence = {i: row.get("timestamp_ms") for i, row in zip(prior, rows) if i is not None}
        details = _confirmed_details(steps, indices, evidence)
        if details is None or ("step_indices" in body and len(body["steps"]) != len(steps)):
            return {"ok": False, "error": "The selected steps do not match this walkthrough."}
        approved = {**learned, "steps": steps, "step_details": details}
        result = {"ok": True, "steps": steps.copy(), "step_details": deepcopy(details)}
        editable = False
        if recorded:
            retry = flow.get("approval_id") and steps == learned["steps"] and indices == prior
            started = flow.get("approval_id") and board.get("approval_id") == flow["approval_id"]
            if not retry and (started or flow.get("question") is not None or flow.get("answer") is not None):
                return {"ok": False, "error": _STALE}
            execution = _execution(approved, indices, flow.get("claim_groups", {}))
            result.update(walkthrough_id=learned["walkthrough_id"], execution=execution,
                          approval_id=flow["approval_id"] if retry else secrets.token_hex(16))
            if retry:
                return result
            editable = learned.get("target") == CLAIMS_ADAPTER and not execution["supported"]
        if board["running"]:
            return {"ok": False, "error": _BUSY}
        # Keep only source offsets for a correctable plan. Never retain omitted actions.
        executable = recorded and result["execution"]["supported"]
        flow.update(learned=approved, step_indices=indices.copy(), confirmed=not editable,
                    execution_approval_id=result["approval_id"] if executable else None,
                    approval_id=result.get("approval_id"), review_frames=evidence if editable else None,
                    question=None, answer=None)
    return result
