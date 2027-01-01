"""Human persona, StyleProfiler, anti-AI-slop sanitizer & safety floor tests."""

from __future__ import annotations

from src.db.models import GuildSettings, ServerStyleProfile
from src.persona import (
    analyze_chat_messages,
    analyze_turn_vibe,
    build_chat_system_prompt,
    enforce_safety_floor,
    is_low_effort_stub,
    sanitize_human_reply,
)


def test_anti_slop_sanitizer_strips_robotic_filler() -> None:
    robotic = "Certainly! As an AI language model, I'd be happy to help! That level role is sitting too high. Let me know if you need anything else!"
    cleaned = sanitize_human_reply(robotic, casing_style="lowercase")
    assert "certainly" not in cleaned.lower()
    assert "as an ai" not in cleaned.lower()
    assert "let me know" not in cleaned.lower()
    assert "that level role is sitting too high" in cleaned.lower()
    assert sanitize_human_reply("I work way harder than you bro.", casing_style="lowercase").startswith("I ")
    assert sanitize_human_reply("i appreciate that bro, i'm on it.", force_natural_case=True) == "I appreciate that bro, I'm on it."
    no_support = sanitize_human_reply("yeah blyat vibes on, fire away if you need anything!", casing_style="lowercase")
    assert "fire away" not in no_support.lower()


def test_stub_detector_catches_one_word_fragments() -> None:
    assert is_low_effort_stub("i", "type a full sentence")
    assert is_low_effort_stub("yep", "blyat")
    assert is_low_effort_stub("by", "how")
    assert is_low_effort_stub("i work", "how are you working")
    assert not is_low_effort_stub("yo what's good", "yo")
    assert not is_low_effort_stub("bro I'm literally carrying this whole server right now", "how")


def test_safety_floor_blocks_slurs_and_self_harm() -> None:
    ok, _ = enforce_safety_floor("bro that match was cooked fr")
    assert ok
    ok_bad, _ = enforce_safety_floor("kys")
    assert not ok_bad


def test_style_profiler_and_turn_vibe_adaptation() -> None:
    msgs = [
        "yo bro this update is lowkey fire fr",
        "ngl we are cooked if we lose this round",
        "bet let's run it back rn",
        "fr lowkey best server vibes",
        "bruh check vc",
        "ok",
        "?",
    ]
    snap = analyze_chat_messages(msgs)
    assert snap.casing_style == "lowercase"
    assert snap.punctuation_style == "minimal"
    assert snap.avg_words >= 8.0
    assert "fr" in snap.top_slang
    assert "lowkey" in snap.top_slang

    roast_vibe = analyze_turn_vibe("stfu bitch wtf is wrong with your code")
    assert roast_vibe.mode == "roast_edgy"
    assert "stfu" in roast_vibe.matched_bad
    assert analyze_turn_vibe("F you").mode == "roast_edgy"
    assert analyze_turn_vibe("Hi").mode == "balanced_homie"

    nice_vibe = analyze_turn_vibe("hey bro thanks so much, appreciate the help!")
    assert nice_vibe.mode == "warm_nice"
    assert "thanks" in nice_vibe.matched_good


def test_chat_prompt_respects_mirror_and_turn_vibe() -> None:
    cfg = GuildSettings(guild_id=1, persona_preset="mirror", profanity_mode="unfiltered_vibe")
    style = ServerStyleProfile(guild_id=1, casing_style="lowercase", punctuation_style="minimal", avg_words=10.5, top_slang_json='["fr","ngl"]', sample_count=50)
    roast_turn = analyze_turn_vibe("stfu idiot")
    prompt_roast = build_chat_system_prompt(
        "The Homies", cfg, style, is_privileged=False, ambient_context="uzaif: yo where is everyone", turn_vibe=roast_turn
    )
    assert "ROAST / UNHINGED" in prompt_roast
    assert "fr, ngl" in prompt_roast

    nice_turn = analyze_turn_vibe("hey bro thank you, appreciate you!")
    prompt_nice = build_chat_system_prompt("The Homies", cfg, style, is_privileged=False, turn_vibe=nice_turn)
    assert "ZERO swearing or bad words" in prompt_nice

    demon_cfg = GuildSettings(guild_id=1, persona_preset="chaos_demon", profanity_mode="unfiltered_vibe")
    prompt_demon = build_chat_system_prompt("The Homies", demon_cfg, style, is_privileged=False, turn_vibe=roast_turn)
    assert "100% UNHINGED ROAST MIRROR" in prompt_demon
    prompt_demon_hi = build_chat_system_prompt(
        "The Homies", demon_cfg, style, is_privileged=False, turn_vibe=analyze_turn_vibe("Hi")
    )
    assert "ZERO swearing or bad words" in prompt_demon_hi


def test_human_gc_bubbles_and_rp_guard() -> None:
    from src.persona import has_cringe_ai_rp, split_human_bubbles

    assert has_cringe_ai_rp("im the actual demon who crawled out of your monitor to steal your ram")
    assert not has_cringe_ai_rp("mf telling me not to reply while @ing me in dead chat")
    assert split_human_bubbles("nah ts is wild || who let u cook bro 💀") == [
        "nah ts is wild",
        "who let u cook bro 💀",
    ]


def test_human_speech_formatter_and_voice_prompt() -> None:
    from src.modules.speech import _split_speech_chunks
    from src.persona import build_voice_chat_system_prompt, format_for_human_speech

    cleaned = format_for_human_speech("yo **what** <@123456789012345678> <a:cat_rage:1587460996203810947> https://example.com")
    assert "<a:" not in cleaned
    assert "https://" not in cleaned
    assert "**" not in cleaned
    assert "yo what bro" in cleaned

    long_speech = " ".join(f"Sentence number {i} is spoken cleanly." for i in range(1, 22))
    assert len(format_for_human_speech(long_speech)) > 550
    chunks = _split_speech_chunks(format_for_human_speech(long_speech), max_chars=250)
    assert len(chunks) >= 2
    assert all(len(c) <= 250 for c in chunks)

    v_prompt = build_voice_chat_system_prompt("Koshor", None, None, vc_name="Chai VC")
    assert "OUT LOUD on a Discord microphone" in v_prompt
    assert "Chai VC" in v_prompt
