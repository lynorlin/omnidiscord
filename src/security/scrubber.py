"""Outbound secret & token scrubber middleware."""

from __future__ import annotations

import re
from collections.abc import Iterable

# Common API key / token regex patterns
TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Discord bot tokens: base64(id).timestamp.hmac
    re.compile(r"[MN][A-Za-z\d]{23,28}\.[A-Za-z\d_-]{6}\.[A-Za-z\d_-]{27,40}"),
    # OpenAI / Anthropic / OpenRouter / generic sk- keys
    re.compile(r"\bsk-(?:proj-|or-v1-|ant-[A-Za-z0-9_-]+-)?[A-Za-z0-9_-]{20,}\b"),
    # Groq & NVIDIA keys
    re.compile(r"\b(?:gsk_|nvapi-)[A-Za-z0-9_-]{20,}\b"),
    # Google / Gemini API keys
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
    # Bearer headers
    re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s\"']+"),
    # Key=value lines for known secret env vars
    re.compile(
        r"(?i)\b(DISCORD_TOKEN|GEMINI_API_KEY|GROQ_API_KEY|SAMBANOVA_API_KEY|NVIDIA_API_KEY|OPENROUTER_API_KEY|OPENAI_API_KEY|ANTHROPIC_API_KEY|DASHBOARD_ADMIN_TOKEN)\s*[:=]\s*([^\s\"']+)"
    ),
)


class SecretScrubber:
    """Redacts exact loaded secrets and known token formats from outbound strings."""

    def __init__(self, exact_secrets: Iterable[str] = ()) -> None:
        self._exact = [s for s in exact_secrets if s and len(s) >= 8]

    def update_secrets(self, exact_secrets: Iterable[str]) -> None:
        self._exact = [s for s in exact_secrets if s and len(s) >= 8]

    def scrub(self, text: str) -> str:
        if not text:
            return text
        cleaned = text
        for secret in self._exact:
            if secret in cleaned:
                cleaned = cleaned.replace(secret, "[REDACTED]")
        for pattern in TOKEN_PATTERNS:
            if pattern.groups >= 1:
                cleaned = pattern.sub(r"\1[REDACTED]", cleaned)
            else:
                cleaned = pattern.sub("[REDACTED]", cleaned)
        return cleaned
