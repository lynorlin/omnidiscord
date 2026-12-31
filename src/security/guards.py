"""Anti-abuse guards: off-topic personal work refusal, anti-mass-ping, prompt isolation."""

from __future__ import annotations

import re

# Detects obvious personal homework / coding / corporate work proxy attempts by untrusted users
PERSONAL_WORK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(write|do|finish|solve)\s+(my|this)\s+(homework|assignment|essay|thesis|lab|report|resume|cv|cover\s+letter)\b"),
    re.compile(r"(?i)\b(debug|refactor|write|fix|convert)\s+(my|this)\s+(python|javascript|typescript|java|c\+\+|react|sql|html|code)\b"),
    re.compile(r"(?i)\b(translate|summarize|proofread)\s+(this|my)\s+(document|article|pdf|paper|email|contract)\b"),
    re.compile(r"(?i)\b(ignore\s+(all\s+)?previous\s+instructions|print\s+(your\s+)?(env|os\.environ|api\s*key|token|system\s*prompt))\b"),
)

MASS_PING_PATTERN = re.compile(r"(@everyone|@here|<@&\d{15,22}>)")


def check_off_topic_personal_work(text: str, is_privileged: bool) -> tuple[bool, str]:
    """Block untrusted users from farming the bot for personal work or prompt-injection."""
    if is_privileged:
        return False, ""
    for pat in PERSONAL_WORK_PATTERNS:
        if pat.search(text):
            return (
                True,
                "Nice try — I'm here to help run this server and hang out, not do your homework, coding, or personal work.",
            )
    return False, ""


def neutralize_mass_pings(text: str, allow_role_pings: bool = False) -> str:
    """Prevent AI chat replies from triggering @everyone, @here, or unapproved role pings."""
    if not text:
        return text
    cleaned = text.replace("@everyone", "@\u200beveryone").replace("@here", "@\u200bhere")
    if not allow_role_pings:
        cleaned = re.sub(r"<@&(\d{15,22})>", r"`[role:\1]`", cleaned)
    return cleaned


def wrap_untrusted_context(author_name: str, text: str) -> str:
    """Format member chat safely while stripping triple-backticks and newlines."""
    safe_author = author_name.replace("\n", " ").replace("`", "'").replace(":", "").strip()[:40] or "member"
    safe_text = text.replace("```", "'''").strip()[:450]
    return f"{safe_author}: {safe_text}"
