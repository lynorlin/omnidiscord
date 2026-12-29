"""Module #1: Strictly Read-Only Analyzer & /learn Cog."""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import select

from src.analyzer import (
    LEARN_TOPICS,
    audit_server,
    diagnose_leveling,
    inspect_bot_runtime,
    render_learn_topic,
)
from src.db.models import LevelConfig, LevelReward, MemberLevel
from src.db.repository import is_module_enabled
from src.utils.permissions import explain_channel_permissions


class AnalyzerCog(commands.Cog):
    """Read-only diagnostics and Discord bot education commands."""

    def __init__(self, bot) -> None:
        self.bot = bot

    @app_commands.command(name="learn", description="Learn how Discord bots work using this server as a live example.")
    @app_commands.describe(topic="Choose a topic to explore")
    @app_commands.choices(
        topic=[
            app_commands.Choice(name="How Discord Bots Work (Gateway vs REST)", value="how-bots-work"),
            app_commands.Choice(name="Permissions & Role Hierarchy", value="permissions-and-hierarchy"),
            app_commands.Choice(name="Gateway Intents & Toggles", value="intents"),
            app_commands.Choice(name="Discord Rate Limits", value="rate-limits"),
            app_commands.Choice(name="Slash Commands & Components V2", value="slash-commands"),
        ]
    )
    async def learn_cmd(self, interaction: discord.Interaction, topic: str = "how-bots-work") -> None:
        bot_member = interaction.guild.me if interaction.guild else None
        text = render_learn_topic(topic if topic in LEARN_TOPICS else "how-bots-work", interaction.guild, bot_member)
        await interaction.response.send_message(text, ephemeral=True)

    analyze_group = app_commands.Group(
        name="analyze",
        description="Read-only inspection of the bot, server security, permissions, and leveling.",
        guild_only=True,
    )

    @analyze_group.command(name="bot", description="Inspect this bot's intents, permissions, and role hierarchy.")
    async def analyze_bot(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        bot_member = interaction.guild.me
        if bot_member is None:
            await interaction.response.send_message("Bot member isn't cached yet.", ephemeral=True)
            return
        report = inspect_bot_runtime(
            interaction.guild,
            bot_member,
            self.bot.intents,
            self.bot.latency,
            len(self.bot.tree.get_commands()),
        )
        await interaction.response.send_message(report.to_markdown()[:1950], ephemeral=True)

    @analyze_group.command(name="server", description="Run a read-only server topology and permission leak audit.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def analyze_server(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        report = audit_server(interaction.guild)
        await interaction.response.send_message(report.to_markdown()[:1950], ephemeral=True)

    @analyze_group.command(name="permissions", description="Check effective permissions for a member in a channel.")
    async def analyze_permissions(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        channel: discord.abc.GuildChannel | None = None,
    ) -> None:
        target_ch = channel or interaction.channel
        if not isinstance(target_ch, discord.abc.GuildChannel):
            await interaction.response.send_message("Run this inside a server channel.", ephemeral=True)
            return
        perms, steps = explain_channel_permissions(member, target_ch)
        key_checks = [
            f"ViewChannel=`{perms.view_channel}`",
            f"SendMessages=`{perms.send_messages}`",
            f"ManageMessages=`{perms.manage_messages}`",
            f"Connect=`{perms.connect}`",
            f"Administrator=`{perms.administrator}`",
        ]
        msg = (
            f"**Permission Check for {member.display_name} in <#{target_ch.id}>:**\n"
            f"{' · '.join(key_checks)}\n\n"
            + "\n".join(f"• {s}" for s in steps)
        )
        await interaction.response.send_message(msg[:1950], ephemeral=True)

    @analyze_group.command(name="leveling", description="Diagnose broken level rewards, hierarchy blocks, and desynced members.")
    async def analyze_leveling(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        bot_member = interaction.guild.me
        if bot_member is None:
            await interaction.response.send_message("Bot member missing from cache.", ephemeral=True)
            return
        async with self.bot.db.session() as session:
            enabled = await is_module_enabled(session, interaction.guild.id, "leveling")
            cfg = await session.get(LevelConfig, interaction.guild.id)
            rewards = list(
                (await session.execute(select(LevelReward).where(LevelReward.guild_id == interaction.guild.id)))
                .scalars()
                .all()
            )
            members = list(
                (await session.execute(select(MemberLevel).where(MemberLevel.guild_id == interaction.guild.id)))
                .scalars()
                .all()
            )
        report = diagnose_leveling(interaction.guild, bot_member, enabled, cfg, rewards, members)
        await interaction.response.send_message(report.to_markdown()[:1950], ephemeral=True)

    @app_commands.command(name="troubleshoot", description="One-click server health check with automatic security & role-sync fixes.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def troubleshoot_cmd(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        bot_member = interaction.guild.me
        if bot_member is None:
            await interaction.response.send_message("Bot member isn't cached yet.", ephemeral=True)
            return

        bot_rep = inspect_bot_runtime(interaction.guild, bot_member, self.bot.intents, self.bot.latency, len(self.bot.tree.get_commands()))
        srv_rep = audit_server(interaction.guild)
        async with self.bot.db.session() as session:
            enabled = await is_module_enabled(session, interaction.guild.id, "leveling")
            cfg = await session.get(LevelConfig, interaction.guild.id)
            rewards = list(
                (await session.execute(select(LevelReward).where(LevelReward.guild_id == interaction.guild.id))).scalars().all()
            )
            members = list(
                (await session.execute(select(MemberLevel).where(MemberLevel.guild_id == interaction.guild.id))).scalars().all()
            )
        lvl_rep = diagnose_leveling(interaction.guild, bot_member, enabled, cfg, rewards, members)

        issues: list[str] = []
        if not bot_rep.intents_status.get("members") or not bot_rep.intents_status.get("message_content"):
            issues.append("Enable both Privileged Intents (`Server Members` & `Message Content`) in Discord Developer Portal.")
        if bot_rep.missing_key_permissions:
            issues.append(f"Bot is missing permissions: {', '.join(bot_rep.missing_key_permissions)}.")
        issues.extend(srv_rep.everyone_risks[:5])
        issues.extend(lvl_rep.reward_issues[:5])
        if lvl_rep.desynced_members_count > 0:
            issues.append(f"{lvl_rep.desynced_members_count} member(s) are missing earned level reward roles.")

        if not issues:
            await interaction.response.send_message("Everything looks healthy — intents, hierarchy, `@everyone` perms, and leveling are all good!", ephemeral=True)
            return

        view = TroubleshootFixView(self.bot, interaction.user.id)
        summary = "**Server Troubleshoot Results:**\n" + "\n".join(f"• {i}" for i in issues[:12])
        await interaction.response.send_message(summary[:1950], view=view, ephemeral=True)


class TroubleshootFixView(discord.ui.View):
    def __init__(self, bot, requester_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.requester_id = requester_id

    @discord.ui.button(label="Auto-Fix Leaks & Sync Level Roles", style=discord.ButtonStyle.success)
    async def auto_fix(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.requester_id or interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Only the admin who ran `/troubleshoot` can apply this.", ephemeral=True)
            return
        bot_member = interaction.guild.me
        if bot_member is None:
            return
        button.disabled = True
        await interaction.response.defer(ephemeral=True)
        from src.operator.schemas import FixLevelRolesArgs, RunSecurityHardeningArgs
        from src.operator.tools.common import ExecutionContext
        from src.operator.tools.configs_workflows import handle_run_security_hardening
        from src.operator.tools.systems import handle_fix_level_roles

        async with self.bot.db.session() as session:
            ctx = ExecutionContext(interaction.guild, interaction.user, bot_member, session, self.bot)
            r1 = await handle_run_security_hardening(ctx, RunSecurityHardeningArgs(revoke_everyone_dangerous_overwrites=True))
            r2 = await handle_fix_level_roles(ctx, FixLevelRolesArgs(remove_unearned=False))
        await interaction.followup.send(f"Done!\n• {r1.message}\n• {r2.message}", ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(AnalyzerCog(bot))
