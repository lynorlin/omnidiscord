"""Shared database repository helpers to keep module queries DRY."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    AIUsageLog,
    ConversationMessage,
    GuildModule,
    GuildSettings,
    LevelConfig,
    ServerStyleProfile,
    SpeechConfig,
)

ALL_MODULES: tuple[str, ...] = (
    "analyzer",
    "ai_operator",
    "workflows",
    "leveling",
    "economy_rpg",
    "moderation",
    "automod",
    "audit_logs",
    "tickets",
    "roles",
    "welcome",
    "temp_voice",
    "tags",
    "message_builder",
    "invites",
    "birthdays",
    "engagement",
    "suggestions_qotd",
    "blueprints",
    "forums",
    "autopublish",
    "games",
    "reputation",
    "events",
    "automation",
    "analytics_backup",
    "speech",
)

FEATURE_PRESETS: dict[str, set[str]] = {
    "starter_essentials": {
        "analyzer",
        "ai_operator",
        "moderation",
        "audit_logs",
        "welcome",
        "roles",
        "tags",
    },
    "gaming_community": {
        "analyzer",
        "ai_operator",
        "workflows",
        "leveling",
        "economy_rpg",
        "moderation",
        "automod",
        "audit_logs",
        "roles",
        "welcome",
        "temp_voice",
        "engagement",
        "games",
        "events",
        "speech",
    },
    "creator_streamer": {
        "analyzer",
        "ai_operator",
        "workflows",
        "leveling",
        "moderation",
        "audit_logs",
        "tickets",
        "roles",
        "welcome",
        "engagement",
        "suggestions_qotd",
        "autopublish",
        "events",
        "automation",
        "speech",
    },
    "coding_support": {
        "analyzer",
        "ai_operator",
        "workflows",
        "moderation",
        "automod",
        "audit_logs",
        "tickets",
        "roles",
        "tags",
        "forums",
        "reputation",
        "analytics_backup",
    },
    "full_suite": set(ALL_MODULES),
}


async def get_or_create_guild(
    session: AsyncSession,
    guild_id: int,
    default_persona_preset: str = "natural",
    default_profanity_mode: str = "clean",
    default_ai_access_mode: str = "all_members",
) -> GuildSettings:
    guild = await session.get(GuildSettings, guild_id)
    if guild is None:
        guild = GuildSettings(
            guild_id=guild_id,
            persona_preset=default_persona_preset,
            profanity_mode=default_profanity_mode,
            ai_access_mode=default_ai_access_mode,
        )
        session.add(guild)
        await session.flush()
    return guild


async def get_or_create_level_config(session: AsyncSession, guild_id: int) -> LevelConfig:
    cfg = await session.get(LevelConfig, guild_id)
    if cfg is None:
        cfg = LevelConfig(guild_id=guild_id)
        session.add(cfg)
        await session.flush()
    return cfg


async def get_or_create_speech_config(
    session: AsyncSession,
    guild_id: int,
    default_voice: str = "en-US-BrianMultilingualNeural",
) -> SpeechConfig:
    cfg = await session.get(SpeechConfig, guild_id)
    if cfg is None:
        cfg = SpeechConfig(guild_id=guild_id, tts_voice=default_voice)
        session.add(cfg)
        await session.flush()
    return cfg


async def get_or_create_style_profile(session: AsyncSession, guild_id: int) -> ServerStyleProfile:
    prof = await session.get(ServerStyleProfile, guild_id)
    if prof is None:
        prof = ServerStyleProfile(guild_id=guild_id)
        session.add(prof)
        await session.flush()
    return prof


async def is_module_enabled(session: AsyncSession, guild_id: int, module_name: str) -> bool:
    if module_name == "analyzer":
        return True
    row = await session.get(GuildModule, (guild_id, module_name))
    if row is None:
        return True
    return row.enabled


async def get_scoped_games_channel_id(session: AsyncSession, guild_id: int) -> int | None:
    row = await session.get(GuildModule, (guild_id, "games"))
    if row is None:
        return None
    ch_id = json.loads(row.config_json or "{}").get("games_channel_id")
    return int(ch_id) if ch_id else None


async def set_module_enabled(
    session: AsyncSession,
    guild_id: int,
    module_name: str,
    enabled: bool,
    config_patch: dict[str, Any] | None = None,
) -> GuildModule:
    if module_name not in ALL_MODULES:
        raise ValueError(f"Unknown module: {module_name}")
    row = await session.get(GuildModule, (guild_id, module_name))
    if row is None:
        row = GuildModule(guild_id=guild_id, module_name=module_name, enabled=enabled)
        session.add(row)
    else:
        row.enabled = enabled
    if config_patch:
        current = json.loads(row.config_json or "{}")
        current.update(config_patch)
        row.config_json = json.dumps(current)
    await session.flush()
    return row


async def get_module_states(session: AsyncSession, guild_id: int) -> dict[str, bool]:
    stmt = select(GuildModule).where(GuildModule.guild_id == guild_id)
    rows = (await session.execute(stmt)).scalars().all()
    state = {name: True for name in ALL_MODULES}
    for row in rows:
        if row.module_name in state:
            state[row.module_name] = row.enabled
    state["analyzer"] = True
    return state


async def apply_feature_preset(session: AsyncSession, guild_id: int, preset_name: str) -> dict[str, bool]:
    if preset_name not in FEATURE_PRESETS:
        raise ValueError(f"Unknown preset '{preset_name}'. Choose: {', '.join(FEATURE_PRESETS)}")
    enabled_set = FEATURE_PRESETS[preset_name]
    result: dict[str, bool] = {}
    for mod in ALL_MODULES:
        on = mod in enabled_set or mod == "analyzer"
        await set_module_enabled(session, guild_id, mod, on)
        result[mod] = on
    return result


async def append_conversation_memory(
    session: AsyncSession,
    guild_id: int,
    channel_id: int,
    user_id: int,
    author_name: str,
    role: str,
    content: str,
    keep_last: int = 15,
) -> None:
    session.add(
        ConversationMessage(
            guild_id=guild_id,
            channel_id=channel_id,
            user_id=user_id,
            author_name=author_name[:64],
            role=role,
            content=content[:2000],
        )
    )
    await session.flush()
    stmt = (
        select(ConversationMessage.id)
        .where(
            ConversationMessage.guild_id == guild_id,
            ConversationMessage.channel_id == channel_id,
        )
        .order_by(ConversationMessage.id.desc())
        .offset(keep_last)
    )
    old_ids = (await session.execute(stmt)).scalars().all()
    if old_ids:
        for old_id in old_ids:
            obj = await session.get(ConversationMessage, old_id)
            if obj is not None:
                await session.delete(obj)


async def get_recent_conversation(
    session: AsyncSession,
    guild_id: int,
    channel_id: int,
    limit: int = 12,
    max_age_minutes: int | None = 15,
) -> list[ConversationMessage]:
    stmt = select(ConversationMessage).where(
        ConversationMessage.guild_id == guild_id,
        ConversationMessage.channel_id == channel_id,
    )
    if max_age_minutes is not None and max_age_minutes > 0:
        cutoff = datetime.now(UTC) - timedelta(minutes=max_age_minutes)
        stmt = stmt.where(ConversationMessage.created_at >= cutoff)
    stmt = stmt.order_by(ConversationMessage.id.desc()).limit(limit)
    rows = list((await session.execute(stmt)).scalars().all())
    rows.reverse()
    return rows


async def get_daily_ai_totals(session: AsyncSession, guild_id: int | None = None) -> tuple[int, float]:
    since = datetime.now(UTC) - timedelta(hours=24)
    stmt = select(
        func.coalesce(func.sum(AIUsageLog.input_tokens + AIUsageLog.output_tokens), 0),
        func.coalesce(func.sum(AIUsageLog.estimated_cost_usd), 0.0),
    ).where(AIUsageLog.created_at >= since, AIUsageLog.blocked_reason.is_(None))
    if guild_id is not None:
        stmt = stmt.where(AIUsageLog.guild_id == guild_id)
    row = (await session.execute(stmt)).one()
    return int(row[0] or 0), float(row[1] or 0.0)


async def get_user_daily_ai_count(session: AsyncSession, guild_id: int, user_id: int) -> int:
    since = datetime.now(UTC) - timedelta(hours=24)
    stmt = select(func.count(AIUsageLog.id)).where(
        AIUsageLog.guild_id == guild_id,
        AIUsageLog.user_id == user_id,
        AIUsageLog.created_at >= since,
        AIUsageLog.blocked_reason.is_(None),
    )
    return int((await session.execute(stmt)).scalar_one() or 0)
