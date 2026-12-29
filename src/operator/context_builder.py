"""Compact read-only guild context serializer for the AI Operator planner."""

from __future__ import annotations

import discord

from src.db.models import LevelConfig, LevelReward


def build_guild_context_summary(
    guild: discord.Guild,
    bot_member: discord.Member,
    level_cfg: LevelConfig | None = None,
    level_rewards: list[LevelReward] | None = None,
) -> str:
    """Serialize compact server IDs, hierarchy, channels, and leveling state."""
    categories = [c for c in guild.categories]
    channels = [c for c in guild.channels if not isinstance(c, discord.CategoryChannel)]
    roles = sorted(
        [r for r in guild.roles if not r.is_default()],
        key=lambda r: r.position,
        reverse=True,
    )

    cat_lines = [f"- {c.name} (id={c.id})" for c in categories[:25]]
    ch_lines = [
        f"- #{c.name} (id={c.id}, type={c.type.name}, cat={c.category.name if c.category else 'none'})"
        for c in channels[:60]
    ]
    role_lines = [
        f"- @{r.name} (id={r.id}, pos={r.position}, manageable={r.position < bot_member.top_role.position})"
        for r in roles[:40]
    ]

    lvl_block = "Leveling: default config"
    if level_cfg is not None:
        rw_txt = ", ".join(f"L{rw.level_required}->role:{rw.role_id}" for rw in (level_rewards or [])) or "none"
        lvl_block = (
            f"Leveling: xp={level_cfg.xp_min}-{level_cfg.xp_max}, cooldown={level_cfg.cooldown_sec}s, "
            f"voice_xp={level_cfg.voice_xp_per_min}/min, stack_roles={level_cfg.stack_roles}, rewards=[{rw_txt}]"
        )

    return (
        f"Server: {guild.name} (id={guild.id}, members={guild.member_count})\n"
        f"Bot top role: @{bot_member.top_role.name} (pos={bot_member.top_role.position}, admin={bot_member.guild_permissions.administrator})\n"
        f"{lvl_block}\n"
        f"Categories:\n" + ("\n".join(cat_lines) or "- none") + "\n"
        "Channels:\n" + ("\n".join(ch_lines) or "- none") + "\n"
        "Roles:\n" + ("\n".join(role_lines) or "- none")
    )
