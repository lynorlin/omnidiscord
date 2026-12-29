"""Read-only full-server topology and security leak auditor."""

from __future__ import annotations

from dataclasses import dataclass, field

import discord


@dataclass(slots=True)
class ServerAuditReport:
    guild_name: str
    member_count: int
    bot_count: int
    category_count: int
    text_channel_count: int
    voice_channel_count: int
    forum_channel_count: int
    role_count: int
    everyone_risks: list[str] = field(default_factory=list)
    powerful_roles: list[str] = field(default_factory=list)
    uncategorized_channels: list[str] = field(default_factory=list)
    empty_roles: list[str] = field(default_factory=list)
    detected_bots: list[str] = field(default_factory=list)

    def to_markdown(self) -> str:
        risks = "\n".join(f"  - {item}" for item in self.everyone_risks[:10]) or "  - None found"
        powerful = "\n".join(f"  - {item}" for item in self.powerful_roles[:10]) or "  - None besides server owner"
        orphan = ", ".join(self.uncategorized_channels[:10]) or "None"
        unused = ", ".join(self.empty_roles[:12]) or "None"
        bots = ", ".join(self.detected_bots[:12]) or "Just me"
        return (
            f"**Server Audit Report — {self.guild_name}** *(Read-Only)*\n"
            f"• Members: `{self.member_count}` (`{self.bot_count}` bots) · Roles: `{self.role_count}`\n"
            f"• Structure: `{self.category_count}` categories · `{self.text_channel_count}` text · "
            f"`{self.voice_channel_count}` voice · `{self.forum_channel_count}` forums\n"
            f"• Detected Bots: {bots}\n\n"
            f"**@everyone Channel Permission Risks:**\n{risks}\n\n"
            f"**High-Privilege Roles:**\n{powerful}\n\n"
            f"• Uncategorized Channels: {orphan}\n"
            f"• Unused Roles (0 members): {unused}"
        )


def audit_server(guild: discord.Guild) -> ServerAuditReport:
    """Inspect server structure, permission leaks, and unused objects strictly read-only."""
    members = list(guild.members)
    bots = [m.display_name for m in members if m.bot]

    everyone = guild.default_role
    everyone_risks: list[str] = []
    if everyone.permissions.use_external_apps:
        everyone_risks.append("Server-wide `@everyone` has `UseExternalApps` enabled (allows external app raid spam!)")
    if everyone.permissions.mention_everyone:
        everyone_risks.append("Server-wide `@everyone` has `MentionEveryone` enabled")
    uncategorized: list[str] = []
    text_cnt = voice_cnt = forum_cnt = cat_cnt = 0

    for ch in guild.channels:
        if isinstance(ch, discord.CategoryChannel):
            cat_cnt += 1
            continue
        if isinstance(ch, discord.TextChannel):
            text_cnt += 1
        elif isinstance(ch, discord.VoiceChannel):
            voice_cnt += 1
        elif isinstance(ch, discord.ForumChannel):
            forum_cnt += 1

        if ch.category_id is None:
            uncategorized.append(f"#{ch.name}")

        ow = ch.overwrites_for(everyone)
        risky_flags: list[str] = []
        if ow.mention_everyone is True or (ow.mention_everyone is None and everyone.permissions.mention_everyone):
            risky_flags.append("MentionEveryone")
        if ow.manage_messages is True or (ow.manage_messages is None and everyone.permissions.manage_messages):
            risky_flags.append("ManageMessages")
        if ow.manage_channels is True or (ow.manage_channels is None and everyone.permissions.manage_channels):
            risky_flags.append("ManageChannels")
        if ow.use_external_apps is True:
            risky_flags.append("UseExternalApps")
        if risky_flags:
            everyone_risks.append(f"`#{ch.name}` lets `@everyone` use `{', '.join(risky_flags)}`")

    powerful_roles: list[str] = []
    empty_roles: list[str] = []
    for role in sorted(guild.roles, key=lambda r: r.position, reverse=True):
        if role.is_default():
            continue
        if len(role.members) == 0 and not role.managed:
            empty_roles.append(f"@{role.name}")
        p = role.permissions
        flags = [
            name
            for name, on in (
                ("Administrator", p.administrator),
                ("ManageGuild", p.manage_guild),
                ("ManageRoles", p.manage_roles),
                ("BanMembers", p.ban_members),
                ("ManageWebhooks", p.manage_webhooks),
            )
            if on
        ]
        if flags:
            powerful_roles.append(f"`@{role.name}` ({len(role.members)} members): {', '.join(flags)}")

    return ServerAuditReport(
        guild_name=guild.name,
        member_count=guild.member_count or len(members),
        bot_count=len(bots),
        category_count=cat_cnt,
        text_channel_count=text_cnt,
        voice_channel_count=voice_cnt,
        forum_channel_count=forum_cnt,
        role_count=len(guild.roles),
        everyone_risks=everyone_risks,
        powerful_roles=powerful_roles,
        uncategorized_channels=uncategorized,
        empty_roles=empty_roles,
        detected_bots=bots,
    )
