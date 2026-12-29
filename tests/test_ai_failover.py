"""Tests for free multi-provider auto-failover (Groq -> Gemini -> SambaNova -> Ollama)."""

from __future__ import annotations

import pytest
from src.ai.provider import AIResponse, FreeFailoverAIProvider, create_ai_provider
from src.config import Settings
from src.security import SecretScrubber


class _FailingProvider:
    async def chat(self, system_prompt, messages, max_output_tokens=300):
        raise RuntimeError("429 Too Many Requests")

    async def plan_tools(self, system_prompt, user_prompt, tool_schemas):
        raise RuntimeError("429 Too Many Requests")


class _HealthyProvider:
    async def chat(self, system_prompt, messages, max_output_tokens=300):
        return AIResponse(text="yo works fine", provider="gemini", model="gemini-2.5-flash")

    async def plan_tools(self, system_prompt, user_prompt, tool_schemas):
        return AIResponse(text="ready", provider="gemini", model="gemini-2.5-flash")


@pytest.mark.asyncio
async def test_auto_free_fails_over_on_rate_limit() -> None:
    router = FreeFailoverAIProvider([_FailingProvider(), _HealthyProvider()])
    resp = await router.chat("sys", [{"role": "user", "content": "hi"}])
    assert resp.text == "yo works fine"
    assert resp.provider == "gemini"


def test_create_ai_provider_builds_auto_free_chain() -> None:
    settings = Settings(
        ai_provider="auto_free",
        groq_api_key="gsk_1234567890abcdefghijklmnop",
        sambanova_api_key="00000000-0000-0000-0000-000000000001,00000000-0000-0000-0000-000000000002",
        gemini_api_key="AIzaSyA12345678901234567890123456789",
    )
    prov = create_ai_provider(settings)
    assert isinstance(prov, FreeFailoverAIProvider)
    assert len(prov.providers) == 5  # groq + samba#1 + samba#2 + gemini + ollama fallback

    scrubber = SecretScrubber(settings.loaded_secrets())
    scrubbed = scrubber.scrub(
        "gsk_1234567890abcdefghijklmnop 00000000-0000-0000-0000-000000000001 "
        "00000000-0000-0000-0000-000000000002 sk-or-v1-1234567890abcdefghijklmnop"
    )
    assert "gsk_" not in scrubbed
    assert "00000000-0000-0000-0000-000000000001" not in scrubbed
    assert "00000000-0000-0000-0000-000000000002" not in scrubbed
    assert "sk-or-v1-" not in scrubbed
