"""All 14 ready-to-use Workflow Templates."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class WorkflowTemplate:
    key: str
    name: str
    description: str
    trigger_type: str
    conditions: list[dict[str, Any]]
    actions: list[dict[str, Any]]
    cooldown_sec: int = 0


WORKFLOW_TEMPLATES: dict[str, WorkflowTemplate] = {
    "member_onboarding": WorkflowTemplate(
        key="member_onboarding",
        name="New Member Onboarding Pipeline",
        description="Welcome new members, drop starter coins, and notify staff if account is brand new.",
        trigger_type="member_join",
        conditions=[],
        actions=[
            {"type": "award_coins", "amount": 50},
            {"type": "send_dm", "text": "Welcome to {server}! Check out the rules and say hi when you're ready."},
        ],
    ),
    "booster_vip": WorkflowTemplate(
        key="booster_vip",
        name="Booster VIP Pipeline",
        description="Reward server boosters with bonus XP, coins, and a celebration shoutout.",
        trigger_type="member_boost",
        conditions=[],
        actions=[
            {"type": "award_xp", "amount": 250},
            {"type": "award_coins", "amount": 500},
            {"type": "send_message", "text": "Big shoutout to {mention} for boosting the server! Enjoy the perks."},
        ],
    ),
    "alt_quarantine": WorkflowTemplate(
        key="alt_quarantine",
        name="Alt-Account Quarantine",
        description="Flag accounts younger than 3 days on join and alert staff.",
        trigger_type="member_join",
        conditions=[{"type": "account_age_days", "lt": 3}],
        actions=[
            {"type": "notify_staff", "text": "Heads up: {mention} joined with an account under 3 days old."},
        ],
    ),
    "help_forum_solver": WorkflowTemplate(
        key="help_forum_solver",
        name="Help Forum Auto-Solver",
        description="Reply to new help forum posts with a quick checklist.",
        trigger_type="message_received",
        conditions=[{"type": "in_channel", "name": "help"}],
        actions=[
            {"type": "add_reaction", "emoji": "🛠️"},
        ],
        cooldown_sec=30,
    ),
    "ticket_cleanup": WorkflowTemplate(
        key="ticket_cleanup",
        name="Ticket Open Greeting",
        description="Acknowledge opened tickets immediately with helpful guidance.",
        trigger_type="ticket_opened",
        conditions=[],
        actions=[
            {"type": "send_message", "text": "Got your ticket, {mention} — drop details or screenshots here and staff will jump in soon."},
        ],
    ),
    "level_20_milestone": WorkflowTemplate(
        key="level_20_milestone",
        name="Level 20 Veteran Celebration",
        description="Reward members hitting Level 20 with bonus coins and an announcement.",
        trigger_type="level_up",
        conditions=[{"type": "member_level", "gte": 20}],
        actions=[
            {"type": "award_coins", "amount": 500},
            {"type": "send_message", "text": "Massive milestone — {mention} just reached **Level 20** (+500 coins)!"},
        ],
    ),
    "dead_chat_reviver": WorkflowTemplate(
        key="dead_chat_reviver",
        name="Dead-Chat Reviver (Quiet Server Spark)",
        description="When chat is idle for 3 hours during daytime, drop a fresh poll or mini-game.",
        trigger_type="channel_idle",
        conditions=[{"type": "idle_minutes_gte", "minutes": 180}],
        actions=[
            {"type": "start_native_poll", "question": "Quick check-in — what's everyone playing or working on today?", "options": ["Gaming", "Chilling / Music", "Coding / Building", "Just lurking"]},
        ],
        cooldown_sec=14400,
    ),
    "daily_mystery_drop": WorkflowTemplate(
        key="daily_mystery_drop",
        name="Daily Mystery Loot Drop",
        description="Drop a claimable XP & Coin crate during active hours.",
        trigger_type="schedule_cron",
        conditions=[],
        actions=[
            {"type": "drop_mystery_crate", "coin_reward": 150, "xp_reward": 100},
        ],
        cooldown_sec=14400,
    ),
    "voice_note_transcriber": WorkflowTemplate(
        key="voice_note_transcriber",
        name="Voice-Note Auto-Transcriber",
        description="Transcribe mobile Discord voice messages (.ogg) into readable text.",
        trigger_type="voice_message_sent",
        conditions=[],
        actions=[
            {"type": "transcribe_audio"},
        ],
    ),
    "no_mic_tts_bridge": WorkflowTemplate(
        key="no_mic_tts_bridge",
        name="No-Mic VC TTS Bridge",
        description="Speak messages from a VC text bridge aloud in voice chat.",
        trigger_type="message_received",
        conditions=[{"type": "in_channel", "name": "no-mic"}],
        actions=[
            {"type": "speak_in_vc"},
        ],
    ),
    "voice_pomodoro": WorkflowTemplate(
        key="voice_pomodoro",
        name="Voice Study / Focus Pomodoro",
        description="Greet users joining study voice and kick off focus sessions.",
        trigger_type="voice_join",
        conditions=[{"type": "in_channel", "name": "study"}],
        actions=[
            {"type": "speak_in_vc", "text": "Welcome to focus voice. Stay locked in!"},
        ],
        cooldown_sec=600,
    ),
    "streak_milestone": WorkflowTemplate(
        key="streak_milestone",
        name="Quest & Streak Celebrations",
        description="Award bonus XP when a member completes daily quests.",
        trigger_type="quest_completed",
        conditions=[],
        actions=[
            {"type": "award_xp", "amount": 75},
            {"type": "send_message", "text": "Nice grind {mention} — quest complete (+75 bonus XP)!"},
        ],
    ),
    "showcase_auto_thread": WorkflowTemplate(
        key="showcase_auto_thread",
        name="Showcase Auto-Thread & Star",
        description="Open a discussion thread and add a star reaction in showcase channels.",
        trigger_type="message_received",
        conditions=[{"type": "in_channel", "name": "showcase"}],
        actions=[
            {"type": "add_reaction", "emoji": "⭐"},
            {"type": "create_thread", "name": "Showcase Feedback"},
        ],
    ),
    "auto_slowmode_guard": WorkflowTemplate(
        key="auto_slowmode_guard",
        name="Auto-Slowmode Traffic Guard",
        description="Automatically enable 5s slowmode during sudden chat spikes.",
        trigger_type="raid_detected",
        conditions=[],
        actions=[
            {"type": "run_auto_slowmode", "seconds": 5},
            {"type": "notify_staff", "text": "Auto-slowmode triggered due to sudden chat/join spike."},
        ],
        cooldown_sec=300,
    ),
}
