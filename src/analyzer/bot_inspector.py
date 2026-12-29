"""Read-only inspector for the bot's own runtime, intents, permissions, and hierarchy."""

from __future__ import annotations

from dataclasses import dataclass, field

import discord


@dataclass(slots=True)
class BotDiagnosticReport:
    guild_name: str
    latency_ms: int
    top_role_name: str
    top_role_position: int
    total_roles: int
    has_administrator: bool
    missing_key_permissions: list[str] = field(default_factory=list)
    intents_status: dict[str, bool] = field(default_factory=dict)
    roles_above_bot: list[str] = field(default_factory=list)
    registered_commands_count: int = 0

    def to_markdown(self) -> str:
        intents_lines = ", ".join(
            f"{name}: {'ON' if val else 'OFF'}" for name, val in self.intents_status.items()
        )
        missing_line = ", ".join(self.missing_key_permissions) if self.missing_key_permissions else "None"
        above_line = ", ".join(self.roles_above_bot[:12]) if self.roles_above_bot else "None (bot is near top)"
        return (
            f"**Bot Runtime Inspection — {self.guild_name}**\n"
            f"• Gateway Ping: `{self.latency_ms} ms` · Slash Commands Loaded: `{self.registered_commands_count}`\n"
            f"• Highest Role: `@{self.top_role_name}` (position `{self.top_role_position}` / `{self.total_roles}`)\n"
            f"• Administrator Perm: `{'YES' if self.has_administrator else 'NO'}` · Missing Key Perms: `{missing_line}`\n"
            f"• Intents: `{intents_lines}`\n"
            f"• Roles Bot Cannot Edit (at/above bot): {above_line}"
        )


def inspect_bot_runtime(
    guild: discord.Guild,
    bot_member: discord.Member,
    intents: discord.Intents,
    latency_sec: float,
    commands_count: int = 0,
) -> BotDiagnosticReport:
    """Inspect bot runtime & role hierarchy strictly read-only."""
    perms = bot_member.guild_permissions
    important = {
        "Manage Channels": perms.manage_channels,
        "Manage Roles": perms.manage_roles,
        "Manage Messages": perms.manage_messages,
        "Moderate Members": perms.moderate_members,
        "Kick Members": perms.kick_members,
        "Ban Members": perms.ban_members,
        "Manage Guild": perms.manage_guild,
        "Manage Webhooks": perms.manage_webhooks,
        "Manage Threads": perms.manage_threads,
        "View Audit Log": perms.view_audit_log,
    }
    missing = [name for name, has in important.items() if not has and not perms.administrator]
    roles_above = [
        f"@{r.name} (pos {r.position})"
        for r in sorted(guild.roles, key=lambda x: x.position, reverse=True)
        if not r.is_default() and r.id != bot_member.top_role.id and r.position >= bot_member.top_role.position
    ]
    return BotDiagnosticReport(
        guild_name=guild.name,
        latency_ms=round(latency_sec * 1000),
        top_role_name=bot_member.top_role.name,
        top_role_position=bot_member.top_role.position,
        total_roles=len(guild.roles),
        has_administrator=perms.administrator,
        missing_key_permissions=missing,
        intents_status={
            "guilds": bool(intents.guilds),
            "members": bool(intents.members),
            "message_content": bool(intents.message_content),
            "voice_states": bool(intents.voice_states),
            "moderation": bool(intents.moderation),
            "automod": bool(intents.auto_moderation),
        },
        roles_above_bot=roles_above,
        registered_commands_count=commands_count,
    )
