"""Module #11: Welcome, Goodbye, Auto-Role, Role-Restore on Rejoin & Boost Alerts."""

from __future__ import annotations

import contextlib
import io
import json

import discord
from discord import app_commands
from discord.ext import commands

from src.db.models import MemberLevel
from src.db.repository import get_or_create_guild, is_module_enabled
from src.utils.card_renderer import render_banner_card
from src.workflows import WorkflowContext


class WelcomeCog(commands.Cog):
    """PNG Welcome banners, leave logs, join auto-roles, role restore, and boost shoutouts."""

    def __init__(self, bot) -> None:
        self.bot = bot

    @app_commands.command(name="welcome-setup", description="Configure welcome/goodbye channels, auto-role, and boost alerts.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def welcome_setup(
        self,
        interaction: discord.Interaction,
        welcome_channel: discord.TextChannel | None = None,
        goodbye_channel: discord.TextChannel | None = None,
        boost_channel: discord.TextChannel | None = None,
        auto_role: discord.Role | None = None,
        restore_roles_on_rejoin: bool | None = None,
    ) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            cfg = await get_or_create_guild(session, interaction.guild.id)
            if welcome_channel is not None:
                cfg.welcome_channel_id = welcome_channel.id
            if goodbye_channel is not None:
                cfg.goodbye_channel_id = goodbye_channel.id
            if boost_channel is not None:
                cfg.boost_channel_id = boost_channel.id
            if auto_role is not None:
                cfg.join_autorole_ids_json = json.dumps([auto_role.id])
            if restore_roles_on_rejoin is not None:
                cfg.restore_roles_on_rejoin = restore_roles_on_rejoin
        await interaction.response.send_message("Saved welcome & onboarding settings.", ephemeral=True)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, member.guild.id, "welcome"):
                return
            cfg = await get_or_create_guild(session, member.guild.id)
            for rid in json.loads(cfg.join_autorole_ids_json or "[]"):
                role = member.guild.get_role(int(rid))
                if role:
                    with contextlib.suppress(discord.HTTPException):
                        await member.add_roles(role, reason="Join autorole")
            if cfg.restore_roles_on_rejoin:
                row = await session.get(MemberLevel, (member.guild.id, member.id))
                if row:
                    for rid in json.loads(row.saved_role_ids_json or "[]"):
                        role = member.guild.get_role(int(rid))
                        if role and not role.managed:
                            with contextlib.suppress(discord.HTTPException):
                                await member.add_roles(role, reason="Restore roles on rejoin")

            await self.bot.workflows.dispatch(
                session, WorkflowContext(guild=member.guild, trigger_type="member_join", member=member)
            )

            ch = member.guild.get_channel(cfg.welcome_channel_id) if cfg.welcome_channel_id else None
            if isinstance(ch, discord.TextChannel):
                text = (
                    cfg.welcome_template.replace("{user}", member.display_name)
                    .replace("{mention}", member.mention)
                    .replace("{server}", member.guild.name)
                    .replace("{memberCount}", str(member.guild.member_count or 0))
                )
                png = render_banner_card(
                    f"Welcome, {member.display_name}!",
                    f"Glad you're here in {member.guild.name}",
                    f"Member #{member.guild.member_count or 0}",
                )
                await ch.send(text, file=discord.File(io.BytesIO(png), filename="welcome.png"))

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if member.bot:
            return
        async with self.bot.db.session() as session:
            cfg = await get_or_create_guild(session, member.guild.id)
            if cfg.restore_roles_on_rejoin:
                row = await session.get(MemberLevel, (member.guild.id, member.id))
                if row is None:
                    row = MemberLevel(guild_id=member.guild.id, user_id=member.id)
                    session.add(row)
                row.saved_role_ids_json = json.dumps(
                    [r.id for r in member.roles if not r.is_default() and not r.managed]
                )
            await self.bot.workflows.dispatch(
                session, WorkflowContext(guild=member.guild, trigger_type="member_leave", member=member)
            )
            if await is_module_enabled(session, member.guild.id, "welcome") and cfg.goodbye_channel_id:
                ch = member.guild.get_channel(cfg.goodbye_channel_id)
                if isinstance(ch, discord.TextChannel):
                    await ch.send(
                        cfg.goodbye_template.replace("{user}", member.display_name).replace("{server}", member.guild.name)
                    )

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if before.premium_since is None and after.premium_since is not None:
            async with self.bot.db.session() as session:
                cfg = await get_or_create_guild(session, after.guild.id)
                await self.bot.workflows.dispatch(
                    session, WorkflowContext(guild=after.guild, trigger_type="member_boost", member=after)
                )
                if cfg.boost_channel_id:
                    ch = after.guild.get_channel(cfg.boost_channel_id)
                    if isinstance(ch, discord.TextChannel):
                        await ch.send(f"Huge thank you to {after.mention} for boosting **{after.guild.name}**!")


async def setup(bot) -> None:
    await bot.add_cog(WelcomeCog(bot))
