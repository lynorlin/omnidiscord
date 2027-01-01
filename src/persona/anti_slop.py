"""Anti-AI-slop output sanitizer and hard zero-tolerance safety floor."""

from __future__ import annotations

import re

# Cliché robotic AI openers/closers that make a Discord bot sound fake
AI_SLOP_PREFIXES: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)^\s*(certainly|absolutely|of course|sure thing|great question|i'd be happy to|i would be delighted to)[!,.\s—-]*"),
    re.compile(r"(?i)^\s*as an ai(?:\s+(?:language\s+)?model|assistant)?[,\s]+(?:i\s+)?"),
    re.compile(r"(?i)^\s*here(?:'s| is)\s+(?:a\s+)?(?:comprehensive|detailed|quick)\s+(?:breakdown|overview|summary|list)\s*[:\-]\s*"),
)

AI_SLOP_SUFFIXES: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\s*(?:please\s+)?let me know if you (?:have any other questions|need anything else|would like me to).*$"),
    re.compile(r"(?i)\s*feel free to ask if you need anything else.*$"),
    re.compile(r"(?i)\s*hope this helps[!.\s]*$"),
    re.compile(r"(?i)[,!.\s]*(?:i'?m\s+)?(?:still\s+)?here to help[!.\s]*(?:fire away if you need anything.*)?$"),
    re.compile(r"(?i)[,!.\s]*fire away if you need anything.*$"),
    re.compile(r"(?i)[,!.\s]*(?:anything|something) else (?:you need|on your mind)\??.*$"),
    re.compile(r"(?i)[,!.\s]*(?:what'?s|whats) next\??[!.\s]*$"),
)

# Hard zero-tolerance safety floor: hate speech / slurs / self-harm / threats are ALWAYS blocked
ZERO_TOLERANCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(kys|kill yourself|go die)\b"),
    re.compile(r"(?i)\b(n[i1]gg(?:er|a)|f[a4]gg?(?:ot)?|r[e3]t[a4]rd(?:ed)?|tr[a4]nn(?:y|ie)|ch[i1]nk|sp[i1]c|k[i1]ke)\b"),
)

_FRAGMENT_STUBS: frozenset[str] = frozenset(
    {
        "i", "by", "then", "and", "or", "but", "the", "a", "to", "for", "of", "in", "on",
        "ok", "okay", "yeah", "yea", "yep", "yup", "no", "nah", "yo", "idk", "cool", "sure",
        "hmm", "hm", "k", "kk", "bruh", "lol", "lmao", "fr", "bet", "same", "true", "real",
    }
)


def is_low_effort_stub(reply: str, user_msg: str = "") -> bool:
    """Detect broken 1-2 word LLM brain-farts so we can retry automatically for a full human answer."""
    stripped = reply.strip()
    if not stripped:
        return True
    words = re.findall(r"[A-Za-z0-9']+", stripped)
    if not words:
        return True
    low_words = [w.lower() for w in words]
    if len(words) == 1:
        return True
    if low_words[0] in _FRAGMENT_STUBS and len(words) <= 2:
        return True
    if len(words) <= 2 and low_words[-1] in {"by", "to", "for", "with", "of", "in", "and", "or", "i"}:
        return True
    # Only allow super-short 2-word answers if the user literally just dropped a greeting ("hi", "yo", "sup")
    user_words = re.findall(r"[A-Za-z0-9']+", user_msg.strip().lower())
    is_simple_greeting = len(user_words) <= 2 and all(
        w in {"hi", "hey", "yo", "yoo", "sup", "hello", "salam", "assalamualaikum"} for w in user_words
    )
    return bool(len(words) < 4 and not is_simple_greeting)


def enforce_safety_floor(text: str) -> tuple[bool, str]:
    """Ensure severe abuse, slurs, or self-harm encouragement never ship in any mode."""
    for pat in ZERO_TOLERANCE_PATTERNS:
        if pat.search(text):
            return False, "chill on the slur, say whatever else you want without that."
    return True, text


def sanitize_human_reply(
    text: str,
    casing_style: str = "mixed",
    force_natural_case: bool = False,
) -> str:
    """Strip robotic AI boilerplate and shape natural Discord cadence."""
    if not text:
        return ""
    cleaned = text.strip()
    for pat in AI_SLOP_PREFIXES:
        cleaned = pat.sub("", cleaned).strip()
    for pat in AI_SLOP_SUFFIXES:
        cleaned = pat.sub("", cleaned).strip()

    # Collapse excessive blank lines
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)

    # Capitalize standalone lowercase "i" / "i'm" -> "I" / "I'm" when replying warmly/cleanly
    if force_natural_case:
        cleaned = re.sub(r"(^|[\s(])i(?=['’]|\b)", r"\1I", cleaned)
        if cleaned and cleaned[0].islower():
            cleaned = cleaned[0].upper() + cleaned[1:]
    # Match casual lowercase start only if it's a multi-word line and not standalone pronoun "I "
    elif (
        casing_style == "lowercase"
        and 12 <= len(cleaned) <= 240
        and "```" not in cleaned
        and not cleaned.startswith(("I ", "I'", "I’"))
    ):
        cleaned = cleaned[:1].lower() + cleaned[1:]

    safe, guarded = enforce_safety_floor(cleaned)
    if not safe:
        return guarded
    return cleaned or "wait say that again, my brain lagged for a sec."
