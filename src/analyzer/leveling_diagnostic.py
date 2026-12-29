"""Read-only Leveling System Diagnostic (detects broken roles, hierarchy issues, and desyncs)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import discord

from src.db.models import LevelConfig, LevelReward, MemberLevel
from src.utils.permissions import can_bot_manage_role

KNOWN_EXTERNAL_LEVEL_BOTS: frozenset[str] = frozenset(
    {"mee6", "arcane", "amaribot", "tatsumaki", "tatsu", "probot", "carl-bot", "polaris", "lurkr"}
)


@dataclass(slots=True)
class LevelingDiagnosticReport:
    guild_name: str
    module_enabled: bool
    external_level_bots: list[str] = field(default_factory=list)
    config_warnings: list[str] = field(default_factory=list)
    reward_issues: list[str] = field(default_factory=list)
    desynced_members_count: int = 0
    desynced_examples: list[str] = field(default_factory=list)
    tracked_members_count: int = 0

    def to_markdown(self) -> str:
        ext = ", ".join(self.external_level_bots) if self.external_level_bots else "None detected"
        cfg_w = "\n".join(f"  - {w}" for w in self.config_warnings) or "  - Config looks healthy"
        rew_i = "\n".join(f"  - {i}" for i in self.reward_issues) or "  - All reward roles are valid and manageable"
        desync = (
            f"{self.desynced_members_count} members missing reward roles "
            f"(e.g. {', '.join(self.desynced_examples[:5])})"
            if self.desynced_members_count
            else "0 desynced members"
        )
        return (
            f"**Leveling Diagnostic — {self.guild_name}** *(Read-Only)*\n"
            f"• Built-in Leveling: `{'ENABLED' if self.module_enabled else 'DISABLED'}` · "
            f"Tracked Members: `{self.tracked_members_count}`\n"
            f"• Other Leveling Bots Found: {ext}\n"
            f"• Member Role Sync: {desync}\n\n"
            f"**Config Checks:**\n{cfg_w}\n\n"
            f"**Role Reward Checks:**\n{rew_i}"
        )


def diagnose_leveling(
    guild: discord.Guild,
    bot_member: discord.Member,
    module_enabled: bool,
    config: LevelConfig | None,
    rewards: list[LevelReward],
    member_rows: list[MemberLevel],
) -> LevelingDiagnosticReport:
    """Analyze leveling configuration, role hierarchy, and member desyncs strictly read-only."""
    external_bots = [
        m.display_name
        for m in guild.members
        if m.bot and m.id != bot_member.id and any(k in m.name.lower() for k in KNOWN_EXTERNAL_LEVEL_BOTS)
    ]

    config_warnings: list[str] = []
    if config is None:
        config_warnings.append("No custom level config saved yet (defaults will apply).")
    else:
        if config.cooldown_sec == 0:
            config_warnings.append("`cooldown_sec` is 0 — members can spam messages to farm XP.")
        if config.xp_max < config.xp_min:
            config_warnings.append(f"`xp_max` ({config.xp_max}) is lower than `xp_min` ({config.xp_min}).")
        try:
            ignored_ch = set(json.loads(config.ignored_channel_ids_json or "[]"))
            text_channels = [c for c in guild.channels if isinstance(c, discord.TextChannel)]
            if text_channels and len(ignored_ch) >= len(text_channels):
                config_warnings.append("Every text channel is ignored — nobody can earn text XP!")
        except (ValueError, TypeError):
            pass

    reward_issues: list[str] = []
    valid_rewards: list[tuple[int, discord.Role]] = []
    for rw in sorted(rewards, key=lambda r: r.level_required):
        role = guild.get_role(rw.role_id)
        if role is None:
            reward_issues.append(f"Level {rw.level_required} points to deleted role ID `{rw.role_id}`.")
            continue
        ok, reason = can_bot_manage_role(bot_member, role)
        if not ok:
            reward_issues.append(f"Level {rw.level_required} (`@{role.name}`): {reason}")
        valid_rewards.append((rw.level_required, role))

    desynced = 0
    examples: list[str] = []
    stack_roles = config.stack_roles if config is not None else True
    for row in member_rows:
        member = guild.get_member(row.user_id)
        if member is None or member.bot:
            continue
        earned = [role for lvl, role in valid_rewards if row.level >= lvl]
        if not earned:
            continue
        expected_ids = {r.id for r in earned} if stack_roles else {earned[-1].id}
        current_ids = {r.id for r in member.roles}
        missing = expected_ids - current_ids
        if missing:
            desynced += 1
            if len(examples) < 5:
                examples.append(member.display_name)

    return LevelingDiagnosticReport(
        guild_name=guild.name,
        module_enabled=module_enabled,
        external_level_bots=external_bots,
        config_warnings=config_warnings,
        reward_issues=reward_issues,
        desynced_members_count=desynced,
        desynced_examples=examples,
        tracked_members_count=len(member_rows),
    )
