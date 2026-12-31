"""When to end a part of the interview if the live model forgets its tool call.

The prompts fix the closing lines ("Great, let's get started." for the warm-up,
"Okay, thanks." for a slot), so a turn made of that line alone means the part is over.
A turn limit catches the rest. Nothing ever ends right after a question.
"""
import re

WARMUP_CLOSING = "greatletsgetstarted"
SLOT_CLOSINGS = {"okaythanks", "okthanks", "okaythankyou", "okthankyou"}
EXTRA_TURNS = 3          # a slot may run max_followups + EXTRA_TURNS interviewer turns
WARMUP_MAX_TURNS = 14    # seven steps plus follow-ups and the candidate's questions


def _letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def fallback_reason(kind: str, text: str, turns: int, max_followups: int | None) -> str | None:
    """kind: "warmup" | "slot" | "closing"; turns: interviewer turns in this part, this one included."""
    text = text.strip()
    if not text or text.endswith("?"):
        return None
    norm = _letters(text)
    if kind == "warmup":
        if norm.startswith(WARMUP_CLOSING):
            return "closing line"
        if turns >= WARMUP_MAX_TURNS:
            return "turn limit"
    elif kind == "slot":
        if norm in SLOT_CLOSINGS:
            return "closing line"
        if max_followups is not None and turns >= max_followups + EXTRA_TURNS:
            return "turn limit"
    elif kind == "closing":
        if "goodbye" in norm or norm.endswith("bye"):
            return "goodbye"
    return None
