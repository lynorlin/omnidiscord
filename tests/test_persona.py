"""Human persona, StyleProfiler, anti-AI-slop sanitizer & safety floor tests."""

from __future__ import annotations

from src.db.models import GuildSettings, ServerStyleProfile
from src.persona import (
    analyze_chat_messages,
    build_chat_system_prompt,
    enforce_safety_floor,
    sanitize_human_reply,
)


def test_anti_slop_sanitizer_strips_robotic_filler() -> None:
    robotic = "Certainly! As an AI language model, I'd be happy to help! That level role is sitting too high. Let me know if you need anything else!"
    cleaned = sanitize_human_reply(robotic, casing_style="lowercase")
    assert "certainly" not in cleaned.lower()
    assert "as an ai" not in cleaned.lower()
    assert "let me know" not in cleaned.lower()
    assert "that level role is sitting too high" in cleaned.lower()


def test_safety_floor_blocks_slurs_and_self_harm() -> None:
    ok, _ = enforce_safety_floor("bro that match was cooked fr")
    assert ok
    ok_bad, _ = enforce_safety_floor("kys")
    assert not ok_bad


def test_style_profiler_learns_server_slang_and_casing() -> None:
    msgs = [
        "yo bro this update is lowkey fire fr",
        "ngl we are cooked if we lose this round",
        "bet let's run it back rn",
        "fr lowkey best server vibes",
        "bruh check vc",
    ]
    snap = analyze_chat_messages(msgs)
    assert snap.casing_style == "lowercase"
    assert snap.punctuation_style == "minimal"
    assert "fr" in snap.top_slang
    assert "lowkey" in snap.top_slang


def test_chat_prompt_respects_mirror_and_language_modes() -> None:
    cfg = GuildSettings(guild_id=1, persona_preset="mirror", profanity_mode="unfiltered_vibe")
    style = ServerStyleProfile(guild_id=1, casing_style="lowercase", punctuation_style="minimal", avg_words=6.5, top_slang_json='["fr","ngl"]', sample_count=50)
    prompt = build_chat_system_prompt("The Homies", cfg, style, is_privileged=False)
    assert "unfiltered_vibe" in prompt
    assert "fr, ngl" in prompt
    assert "NEVER say" in prompt
