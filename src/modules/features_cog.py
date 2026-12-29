"""Module #3 & Feature Control Panel: /features (Components V2) + /workflow + background timers."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import discord
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import select

from src.db.models import GuildModule, ServerWorkflow
from src.db.repository import (
    ALL_MODULES,
    FEATURE_PRESETS,
    apply_feature_preset,
    get_module_states,
    set_module_enabled,
)
from src.workflows import WORKFLOW_TEMPLATES, WorkflowContext


class FeaturesControlView(discord.ui.LayoutView):
    """Components V2 interactive Feature Options Panel."""

    def __init__(self, bot, guild_id: int, requester_id: int, state: dict[str, bool], page: int = 0) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.guild_id = guild_id
        self.requester_id = requester_id
        self.state = state
        self.page = page

        per_page = 14
        start = page * per_page
        chunk = list(ALL_MODULES)[start : start + per_page]
        lines = [f"• **{m}**: `{'ON' if state.get(m, True) else 'OFF'}`" for m in chunk]

        self.header = discord.ui.TextDisplay(
            f"### Feature Options (Page {page + 1}/2)\n" + "\n".join(lines)
        )

        # Module selector dropdown for toggling any module in this page
        options = [
            discord.SelectOption(
                label=f"{m} ({'ON' if state.get(m, True) else 'OFF'})",
                value=m,
                description=f"Toggle {m} on or off",
            )
            for m in chunk
        ]
        self.toggle_select = discord.ui.Select(placeholder="Pick a module to toggle ON/OFF...", options=options)
        self.toggle_select.callback = self._on_toggle  # type: ignore[method-assign]

        preset_options = [
            discord.SelectOption(label="Starter Essentials", value="starter_essentials"),
            discord.SelectOption(label="Gaming Community", value="gaming_community"),
            discord.SelectOption(label="Creator / Streamer Hub", value="creator_streamer"),
            discord.SelectOption(label="Coding & Support", value="coding_support"),
            discord.SelectOption(label="Full Everything-On Suite", value="full_suite"),
        ]
        self.preset_select = discord.ui.Select(placeholder="Apply a 1-click Server Preset...", options=preset_options)
        self.preset_select.callback = self._on_preset  # type: ignore[method-assign]

        self.page_btn = discord.ui.Button(
            label="Next Page" if page == 0 else "Previous Page",
            style=discord.ButtonStyle.secondary,
        )
        self.page_btn.callback = self._on_page  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                self.header,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.ActionRow(self.toggle_select),
                discord.ui.ActionRow(self.preset_select),
                discord.ui.ActionRow(self.page_btn),
                accent_colour=discord.Colour.blurple(),
            )
        )

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message("Run `/features` yourself to edit options.", ephemeral=True)
            return False
        return True

    async def _on_toggle(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        mod = self.toggle_select.values[0]
        new_val = not self.state.get(mod, True)
        async with self.bot.db.session() as session:
            await set_module_enabled(session, self.guild_id, mod, new_val)
            fresh = await get_module_states(session, self.guild_id)
        await interaction.response.edit_message(
            view=FeaturesControlView(self.bot, self.guild_id, self.requester_id, fresh, self.page)
        )

    async def _on_preset(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        preset = self.preset_select.values[0]
        async with self.bot.db.session() as session:
            fresh = await apply_feature_preset(session, self.guild_id, preset)
        await interaction.response.edit_message(
            view=FeaturesControlView(self.bot, self.guild_id, self.requester_id, fresh, self.page)
        )

    async def _on_page(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        next_page = 1 if self.page == 0 else 0
        await interaction.response.edit_message(
            view=FeaturesControlView(self.bot, self.guild_id, self.requester_id, self.state, next_page)
        )


class FeaturesAndWorkflowsCog(commands.Cog):
    """Feature toggles, presets, /workflow automation manager, and dead-chat reviver loop."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self._last_channel_activity: dict[int, datetime] = {}

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if not self.idle_reviver_loop.is_running():
            self.idle_reviver_loop.start()

    async def cog_unload(self) -> None:
        if self.idle_reviver_loop.is_running():
            self.idle_reviver_loop.cancel()

    @app_commands.command(name="features", description="Open the interactive Feature Options Panel to toggle any module or preset.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def features_cmd(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            state = await get_module_states(session, interaction.guild.id)
        view = FeaturesControlView(self.bot, interaction.guild.id, interaction.user.id, state, page=0)
        await interaction.response.send_message(view=view, ephemeral=True)

    @app_commands.command(name="preset", description="Apply a one-click server feature preset.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(
        name=[
            app_commands.Choice(name="Starter Essentials", value="starter_essentials"),
            app_commands.Choice(name="Gaming Community", value="gaming_community"),
            app_commands.Choice(name="Creator / Streamer Hub", value="creator_streamer"),
            app_commands.Choice(name="Coding & Support", value="coding_support"),
            app_commands.Choice(name="Full Suite (Everything ON)", value="full_suite"),
        ]
    )
    async def preset_cmd(self, interaction: discord.Interaction, name: str) -> None:
        assert interaction.guild is not None
        if name not in FEATURE_PRESETS:
            await interaction.response.send_message("Unknown preset.", ephemeral=True)
            return
        async with self.bot.db.session() as session:
            state = await apply_feature_preset(session, interaction.guild.id, name)
        active = sum(1 for v in state.values() if v)
        await interaction.response.send_message(f"Applied preset **{name}** ({active} modules active).", ephemeral=True)

    workflow_group = app_commands.Group(
        name="workflow",
        description="Automate your server with Trigger -> Condition -> Action workflows.",
        guild_only=True,
    )

    @workflow_group.command(name="templates", description="Browse or install one of the 14 built-in workflow templates.")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(
        install=[app_commands.Choice(name=t.name[:90], value=t.key) for t in WORKFLOW_TEMPLATES.values()]
    )
    async def workflow_templates(self, interaction: discord.Interaction, install: str | None = None) -> None:
        assert interaction.guild is not None
        if install is None:
            lines = [f"• **{t.name}** (`{t.key}`): {t.description}" for t in WORKFLOW_TEMPLATES.values()]
            await interaction.response.send_message("\n".join(lines)[:1950], ephemeral=True)
            return

        tpl = WORKFLOW_TEMPLATES.get(install)
        if tpl is None:
            await interaction.response.send_message("Template not found.", ephemeral=True)
            return
        async with self.bot.db.session() as session:
            wf = ServerWorkflow(
                guild_id=interaction.guild.id,
                name=tpl.name,
                trigger_type=tpl.trigger_type,
                conditions_json=json.dumps(tpl.conditions),
                actions_json=json.dumps(tpl.actions),
                cooldown_sec=tpl.cooldown_sec,
                enabled=True,
            )
            session.add(wf)
            await session.flush()
        await interaction.response.send_message(f"Installed & enabled workflow **{tpl.name}** (`#{wf.id}`).", ephemeral=True)

    @workflow_group.command(name="list", description="List workflows configured in this server.")
    async def workflow_list(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            rows = (
                await session.execute(select(ServerWorkflow).where(ServerWorkflow.guild_id == interaction.guild.id))
            ).scalars().all()
        if not rows:
            await interaction.response.send_message("No workflows yet — try `/workflow templates`!", ephemeral=True)
            return
        text = "\n".join(
            f"`#{w.id}` **{w.name}** · trigger=`{w.trigger_type}` · `{'ON' if w.enabled else 'OFF'}`"
            for w in rows
        )
        await interaction.response.send_message(text[:1950], ephemeral=True)

    @workflow_group.command(name="toggle", description="Pause or resume a workflow by ID.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def workflow_toggle(self, interaction: discord.Interaction, workflow_id: int, enabled: bool) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            wf = await session.get(ServerWorkflow, workflow_id)
            if wf is None or wf.guild_id != interaction.guild.id:
                await interaction.response.send_message("Workflow not found.", ephemeral=True)
                return
            wf.enabled = enabled
        await interaction.response.send_message(f"Workflow `#{workflow_id}` set to `{'ON' if enabled else 'OFF'}`.", ephemeral=True)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return
        self._last_channel_activity[message.channel.id] = datetime.now(UTC)
        async with self.bot.db.session() as session:
            await self.bot.workflows.dispatch(
                session,
                WorkflowContext(
                    guild=message.guild,
                    trigger_type="message_received",
                    member=message.author if isinstance(message.author, discord.Member) else None,
                    channel=message.channel,
                    message=message,
                ),
            )

    @tasks.loop(minutes=15)
    async def idle_reviver_loop(self) -> None:
        now = datetime.now(UTC)
        async with self.bot.db.session() as session:
            rows = (
                await session.execute(select(GuildModule).where(GuildModule.module_name == "workflows", GuildModule.enabled.is_(True)))
            ).scalars().all()
            for row in rows:
                cfg = json.loads(row.config_json or "{}")
                if not cfg.get("dead_chat_enabled"):
                    continue
                ch_id = cfg.get("dead_chat_channel_id")
                idle_mins_req = int(cfg.get("dead_chat_idle_minutes", 180))
                guild = self.bot.get_guild(row.guild_id)
                ch = guild.get_channel(ch_id) if guild and ch_id else None
                if guild is None or not isinstance(ch, discord.TextChannel):
                    continue
                last = self._last_channel_activity.get(ch.id)
                if last is None:
                    self._last_channel_activity[ch.id] = now
                    continue
                idle_mins = int((now - last).total_seconds() // 60)
                if idle_mins >= idle_mins_req:
                    await self.bot.workflows.dispatch(
                        session,
                        WorkflowContext(guild=guild, trigger_type="channel_idle", channel=ch, idle_minutes=idle_mins),
                    )
                    self._last_channel_activity[ch.id] = now

    @idle_reviver_loop.before_loop
    async def before_idle_loop(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot) -> None:
    await bot.add_cog(FeaturesAndWorkflowsCog(bot))
