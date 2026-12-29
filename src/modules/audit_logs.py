"""Module #8: Deep Audit Logs (Edits, Deletes, Ghost Pings, Voice State, Roles, Joins/Leaves)."""

from __future__ import annotations

import contextlib

import discord
from discord.ext import commands

from src.db.repository import get_or_create_guild, is_module_enabled


class AuditLogsCog(commands.Cog):
    """Comprehensive event logging with dedicated or unified channels."""

    def __init__(self, bot) -> None:
        self.bot = bot

    async def _send_log(self, guild: discord.Guild, route: str, text: str) -> None:
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, guild.id, "audit_logs"):
                return
            cfg = await get_or_create_guild(session, guild.id)
            ch_id = getattr(cfg, route, None) or cfg.audit_log_channel_id
        if not ch_id:
            return
        ch = guild.get_channel(ch_id)
        if isinstance(ch, discord.TextChannel):
            with contextlib.suppress(discord.HTTPException):
                await ch.send(text[:1950])

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        if message.guild is None or message.author.bot:
            return
        ghost = ""
        if message.mentions or message.role_mentions or message.mention_everyone:
            ghost = " **[GHOST PING ALERT]**"
        content = (message.content or "[no text]")[:500]
        await self._send_log(
            message.guild,
            "message_log_channel_id",
            f"**Message Deleted** in <#{message.channel.id}> by {message.author.mention}{ghost}:\n> {content}",
        )

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if before.guild is None or before.author.bot or before.content == after.content:
            return
        await self._send_log(
            before.guild,
            "message_log_channel_id",
            f"**Message Edited** in <#{before.channel.id}> by {before.author.mention}:\n"
            f"Before: `{before.content[:300]}`\nAfter: `{after.content[:300]}`",
        )

    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        if member.bot:
            return
        if before.channel is None and after.channel is not None:
            msg = f"**Voice Join:** {member.mention} joined <#{after.channel.id}>"
        elif before.channel is not None and after.channel is None:
            msg = f"**Voice Leave:** {member.mention} left <#{before.channel.id}>"
        elif before.channel != after.channel and after.channel is not None and before.channel is not None:
            msg = f"**Voice Move:** {member.mention} moved `{before.channel.name}` -> `{after.channel.name}`"
        else:
            return
        await self._send_log(member.guild, "voice_log_channel_id", msg)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if before.nick != after.nick:
            await self._send_log(
                after.guild,
                "member_log_channel_id",
                f"**Nickname Changed:** {after.mention} (`{before.nick or before.name}` -> `{after.nick or after.name}`)",
            )
        if before.roles != after.roles:
            added = [r.name for r in after.roles if r not in before.roles]
            removed = [r.name for r in before.roles if r not in after.roles]
            parts = []
            if added:
                parts.append(f"+roles: {', '.join(added)}")
            if removed:
                parts.append(f"-roles: {', '.join(removed)}")
            if parts:
                await self._send_log(after.guild, "member_log_channel_id", f"**Roles Updated** for {after.mention}: {' | '.join(parts)}")


async def setup(bot) -> None:
    await bot.add_cog(AuditLogsCog(bot))
