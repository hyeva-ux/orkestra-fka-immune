"""Controlled wording for the one rule supported by the Harbourline desk."""

_LIVE = "I checked the claims payment process against past records."
_PREVIEW = "In this simulation, I checked how claims are paid."
_SCRIPTED = "I ran a scripted check on past claim payments."
_ISSUE = "The process could pay a claim while an investigation is still open."
_QUESTION = "Should I hold those payments for human review?"
_EXTRA = "The proposed check also held some payments that were not flagged."
_MISSED = "The proposed check missed some flagged payments."
_UNCERTAIN = "The proposed check still needs more testing."


def _script(intro, caution):
    return " ".join(s for s in (intro, _ISSUE, caution, _QUESTION) if s)


def narration(entries, question, *, preview, live):
    """Select sentences using only the checked rule and this run's code-scored evidence."""
    intro = _PREVIEW if preview else _LIVE if live else _SCRIPTED
    test = next((e for e in reversed(entries)
                 if e.get("agent") == "code" and e.get("kind") == "backtest"), {})
    flagged, caught, extra = (test.get(k) for k in ("flagged", "stopped", "wrongly_blocked"))
    caution = ""
    if not all(type(n) is int and n >= 0 for n in (flagged, caught, extra)) or caught > flagged:
        caution = _UNCERTAIN
    elif extra:
        caution = _EXTRA
    elif caught < flagged:
        caution = _MISSED
    elif not flagged or (not preview and question.get("duel_verified") is not True):
        caution = _UNCERTAIN
    return _script(intro, caution)


# Even a corrupted local question must never become free-form model instructions.
VOICE_SCRIPTS = frozenset(_script(intro, caution) for intro in (_LIVE, _SCRIPTED)
                          for caution in ("", _EXTRA, _MISSED, _UNCERTAIN))
