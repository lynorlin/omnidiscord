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
)

# Hard zero-tolerance safety floor: hate speech / slurs / self-harm / threats are ALWAYS blocked
ZERO_TOLERANCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(kys|kill yourself|go die)\b"),
    re.compile(r"(?i)\b(n[i1]gg(?:er|a)|f[a4]gg?(?:ot)?|r[e3]t[a4]rd(?:ed)?|tr[a4]nn(?:y|ie)|ch[i1]nk|sp[i1]c|k[i1]ke)\b"),
)


def enforce_safety_floor(text: str) -> tuple[bool, str]:
    """Ensure severe abuse, slurs, or self-harm encouragement never ship in any mode."""
    for pat in ZERO_TOLERANCE_PATTERNS:
        if pat.search(text):
            return False, "Whoa, keeping it chill — I don't repeat slurs or harmful stuff."
    return True, text


def sanitize_human_reply(text: str, casing_style: str = "mixed") -> str:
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

    # Match casual lowercase server vibe if requested & safe
    if casing_style == "lowercase" and len(cleaned) <= 240 and "```" not in cleaned:
        cleaned = cleaned[:1].lower() + cleaned[1:]

    safe, guarded = enforce_safety_floor(cleaned)
    if not safe:
        return guarded
    return cleaned or "yeah?"
