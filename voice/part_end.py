"""When to end a part of the interview if the live model forgets its tool call.

The prompts fix the closing lines ("Great, let's get started." for the warm-up,
"Okay, thanks." for a slot), so a turn made of that line alone means the part is over.
A turn limit catches the rest. Nothing ever ends right after a question.
"""
import re

WARMUP_CLOSING = "greatletsgetstarted"
SLOT_CLOSINGS = {"okaythanks", "okthanks", "okaythankyou", "okthankyou"}
EXTRA_ANSWERS = 2        # a slot ends after max_followups + EXTRA_ANSWERS substantive candidate answers
SUBSTANTIVE_WORDS = 15   # a candidate turn counts as an answer only with at least this many words
WARMUP_MAX_TURNS = 14    # seven steps plus follow-ups and the candidate's questions


def is_substantive(candidate_text: str) -> bool:
    """Clarification requests ("sorry, can you repeat?") and half sentences cut off by an
    interruption are not answers, so they must not use up a slot's follow-ups."""
    return len(candidate_text.split()) >= SUBSTANTIVE_WORDS


def _letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def fallback_reason(kind: str, text: str, turns: int, max_followups: int | None, answers: int = 0) -> str | None:
    """kind: "warmup" | "slot" | "closing"; turns: interviewer turns in this part, this one included;
    answers: substantive candidate answers in this part so far."""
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
        if max_followups is not None and answers >= max_followups + EXTRA_ANSWERS:
            return "answer limit"
    elif kind == "closing":
        if "goodbye" in norm or norm.endswith("bye"):
            return "goodbye"
    return None
