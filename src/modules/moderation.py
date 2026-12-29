"""Modules #6 & #7: Moderation, Case History, Escalation Rules, Anti-Raid & AutoMod."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import func, select

from src.db.models import EscalationRule, ModCase
from src.db.repository import get_or_create_guild, is_module_enabled
from src.utils.permissions import can_actor_moderate_member, can_bot_moderate_member
from src.workflows import WorkflowContext


class ModerationCog(commands.Cog):
    """Moderation commands, case tracking, escalation rules, and anti-raid protection."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self._join_buckets: dict[int, deque[float]] = defaultdict(deque)
        self._spam_buckets: dict[tuple[int, int], deque[float]] = defaultdict(deque)

    async def _record_case(
        self,
        guild: discord.Guild,
        action: str,
        target_id: int,
        mod_id: int,
        reason: str,
        duration_sec: int | None = None,
    ) -> int:
        async with self.bot.db.session() as session:
            stmt = select(func.coalesce(func.max(ModCase.case_number), 0)).where(ModCase.guild_id == guild.id)
            num = int((await session.execute(stmt)).scalar_one() or 0) + 1
            session.add(
                ModCase(
                    guild_id=guild.id,
                    case_number=num,
                    action=action,
                    target_user_id=target_id,
                    moderator_user_id=mod_id,
                    reason=reason,
                    duration_sec=duration_sec,
                )
            )
            gcfg = await get_or_create_guild(session, guild.id)
            log_ch = guild.get_channel(gcfg.mod_log_channel_id) if gcfg.mod_log_channel_id else None
        if isinstance(log_ch, discord.TextChannel):
            await log_ch.send(
                f"**Case #{num} (`{action.upper()}`)** · Target `<@{target_id}>` · Mod `<@{mod_id}>` · {reason}"
            )
        return num

    @app_commands.command(name="warn", description="Warn a member and check automatic escalation thresholds.")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.has_permissions(moderate_members=True)
    async def warn_cmd(self, interaction: discord.Interaction, member: discord.Member, reason: str = "Rule violation") -> None:
        assert interaction.guild is not None
        assert isinstance(interaction.user, discord.Member)
        actor_ok, actor_msg = can_actor_moderate_member(interaction.user, member)
        if not actor_ok:
            await interaction.response.send_message(actor_msg, ephemeral=True)
            return
        case_num = await self._record_case(interaction.guild, "warn", member.id, interaction.user.id, reason)
        extra = ""
        async with self.bot.db.session() as session:
            warns_cnt = int(
                (
                    await session.execute(
                        select(func.count(ModCase.id)).where(
                            ModCase.guild_id == interaction.guild.id,
                            ModCase.target_user_id == member.id,
                            ModCase.action == "warn",
                            ModCase.active.is_(True),
                        )
                    )
                ).scalar_one()
                or 0
            )
            rules = list(
                (
                    await session.execute(
                        select(EscalationRule)
                        .where(EscalationRule.guild_id == interaction.guild.id, EscalationRule.warn_threshold <= warns_cnt)
                        .order_by(EscalationRule.warn_threshold.desc())
                    )
                )
                .scalars()
                .all()
            )
            if rules and interaction.guild.me:
                rule = rules[0]
                ok, _ = can_bot_moderate_member(interaction.guild.me, member)
                if ok and rule.action == "timeout":
                    await member.timeout(discord.utils.utcnow() + timedelta(seconds=rule.duration_sec), reason="Warn escalation")
                    extra = f" Auto-timed out for `{rule.duration_sec}s` ({warns_cnt} warns)."
                elif ok and rule.action == "kick":
                    await member.kick(reason="Warn escalation")
                    extra = f" Auto-kicked ({warns_cnt} warns)."
        await interaction.response.send_message(f"Warned {member.mention} (Case #{case_num}): {reason}.{extra}")

    @app_commands.command(name="timeout", description="Timeout a member for a number of minutes (0 to clear).")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.has_permissions(moderate_members=True)
    async def timeout_cmd(
        self, interaction: discord.Interaction, member: discord.Member, minutes: int = 10, reason: str = "Moderator timeout"
    ) -> None:
        assert interaction.guild is not None
        assert isinstance(interaction.user, discord.Member)
        actor_ok, actor_msg = can_actor_moderate_member(interaction.user, member)
        if not actor_ok:
            await interaction.response.send_message(actor_msg, ephemeral=True)
            return
        if interaction.guild.me:
            ok, msg = can_bot_moderate_member(interaction.guild.me, member)
            if not ok:
                await interaction.response.send_message(msg, ephemeral=True)
                return
        until = None if minutes <= 0 else discord.utils.utcnow() + timedelta(minutes=minutes)
        await member.timeout(until, reason=reason)
        case_num = await self._record_case(interaction.guild, "timeout", member.id, interaction.user.id, reason, minutes * 60)
        await interaction.response.send_message(f"Timed out {member.mention} for `{minutes}m` (Case #{case_num}).")

    @app_commands.command(name="kick", description="Kick a member from the server.")
    @app_commands.guild_only()
    @app_commands.default_permissions(kick_members=True)
    @app_commands.checks.has_permissions(kick_members=True)
    async def kick_cmd(self, interaction: discord.Interaction, member: discord.Member, reason: str = "Kicked by moderator") -> None:
        assert interaction.guild is not None
        assert isinstance(interaction.user, discord.Member)
        actor_ok, actor_msg = can_actor_moderate_member(interaction.user, member)
        if not actor_ok:
            await interaction.response.send_message(actor_msg, ephemeral=True)
            return
        if interaction.guild.me:
            ok, msg = can_bot_moderate_member(interaction.guild.me, member)
            if not ok:
                await interaction.response.send_message(msg, ephemeral=True)
                return
        await member.kick(reason=reason)
        case_num = await self._record_case(interaction.guild, "kick", member.id, interaction.user.id, reason)
        await interaction.response.send_message(f"Kicked **{member.display_name}** (Case #{case_num}).")

    @app_commands.command(name="ban", description="Ban a member from the server.")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.checks.has_permissions(ban_members=True)
    async def ban_cmd(
        self, interaction: discord.Interaction, member: discord.Member, reason: str = "Banned by moderator", delete_days: int = 0
    ) -> None:
        assert interaction.guild is not None
        assert isinstance(interaction.user, discord.Member)
        actor_ok, actor_msg = can_actor_moderate_member(interaction.user, member)
        if not actor_ok:
            await interaction.response.send_message(actor_msg, ephemeral=True)
            return
        if interaction.guild.me:
            ok, msg = can_bot_moderate_member(interaction.guild.me, member)
            if not ok:
                await interaction.response.send_message(msg, ephemeral=True)
                return
        await member.ban(reason=reason, delete_message_days=max(0, min(7, delete_days)))
        case_num = await self._record_case(interaction.guild, "ban", member.id, interaction.user.id, reason)
        await interaction.response.send_message(f"Banned **{member.display_name}** (Case #{case_num}).")

    @app_commands.command(name="purge", description="Delete recent messages in this channel (optionally filtered).")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.checks.has_permissions(manage_messages=True)
    async def purge_cmd(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, 1, 100] = 20,
        from_user: discord.Member | None = None,
        bots_only: bool = False,
    ) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message("Run this in a text channel.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)

        def _check(m: discord.Message) -> bool:
            if from_user and m.author.id != from_user.id:
                return False
            return not (bots_only and not m.author.bot)

        deleted = await interaction.channel.purge(limit=amount, check=_check)
        await interaction.followup.send(f"Deleted `{len(deleted)}` messages.", ephemeral=True)

    @app_commands.command(name="cases", description="View moderation case history for a member.")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.has_permissions(moderate_members=True)
    async def cases_cmd(self, interaction: discord.Interaction, member: discord.Member) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            rows = list(
                (
                    await session.execute(
                        select(ModCase)
                        .where(ModCase.guild_id == interaction.guild.id, ModCase.target_user_id == member.id)
                        .order_by(ModCase.case_number.desc())
                        .limit(10)
                    )
                )
                .scalars()
                .all()
            )
        if not rows:
            await interaction.response.send_message(f"No mod cases on record for {member.display_name}.", ephemeral=True)
            return
        lines = [f"`#{c.case_number}` **{c.action.upper()}** — {c.reason}" for c in rows]
        await interaction.response.send_message(f"**Cases for {member.display_name}**\n" + "\n".join(lines), ephemeral=True)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        now = time.monotonic()
        bucket = self._join_buckets[member.guild.id]
        bucket.append(now)
        while bucket and (now - bucket[0]) > 15.0:
            bucket.popleft()
        if len(bucket) >= 10:
            async with self.bot.db.session() as session:
                if await is_module_enabled(session, member.guild.id, "automod"):
                    await self.bot.workflows.dispatch(
                        session,
                        WorkflowContext(guild=member.guild, trigger_type="raid_detected", member=member),
                    )


async def setup(bot) -> None:
    await bot.add_cog(ModerationCog(bot))
