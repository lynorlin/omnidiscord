"""Module #9: Multi-Panel Support Tickets with Intake Modals & HTML/Markdown Transcripts."""

from __future__ import annotations

import html
import io
import json
from datetime import UTC, datetime
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import select

from src.db.models import Ticket, TicketPanel
from src.db.repository import is_module_enabled
from src.workflows import WorkflowContext


class TicketIntakeModal(discord.ui.Modal, title="Open Support Ticket"):
    subject = discord.ui.TextInput(label="What do you need help with?", max_length=100)
    details = discord.ui.TextInput(label="Describe the issue", style=discord.TextStyle.paragraph, max_length=1000)

    def __init__(self, cog: TicketsCog, category_name: str, panel_id: int) -> None:
        super().__init__()
        self.cog = cog
        self.category_name = category_name
        self.panel_id = panel_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.create_ticket_channel(
            interaction,
            self.panel_id,
            self.category_name,
            {"subject": str(self.subject), "details": str(self.details)},
        )


class TicketControlView(discord.ui.View):
    def __init__(self, cog: TicketsCog) -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Claim Ticket", style=discord.ButtonStyle.primary, custom_id="ticket_claim_btn")
    async def claim(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if interaction.channel is None or interaction.guild is None:
            return
        async with self.cog.bot.db.session() as session:
            t = (await session.execute(select(Ticket).where(Ticket.channel_id == interaction.channel.id))).scalar_one_or_none()
            if t:
                t.claimed_by_user_id = interaction.user.id
        await interaction.response.send_message(f"Ticket claimed by {interaction.user.mention}.")

    @discord.ui.button(label="Close & Save Transcript", style=discord.ButtonStyle.danger, custom_id="ticket_close_btn")
    async def close(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self.cog.close_ticket_channel(interaction, reason="Closed via button")


class TicketOpenPanelView(discord.ui.View):
    def __init__(self, cog: TicketsCog, panel_id: int, categories: list[str]) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.panel_id = panel_id
        for cat in categories[:5]:
            btn = discord.ui.Button(
                label=cat[:80],
                style=discord.ButtonStyle.primary,
                custom_id=f"ticket_open:{panel_id}:{cat[:30]}",
            )
            btn.callback = self._make_cb(cat)  # type: ignore[method-assign]
            self.add_item(btn)

    def _make_cb(self, cat: str):
        async def _cb(interaction: discord.Interaction) -> None:
            await interaction.response.send_modal(TicketIntakeModal(self.cog, cat, self.panel_id))
        return _cb


class TicketsCog(commands.Cog):
    """Support Ticket system with intake modals, claim controls, and HTML+MD transcripts."""

    def __init__(self, bot) -> None:
        self.bot = bot

    async def create_ticket_channel(
        self,
        interaction: discord.Interaction,
        panel_id: int,
        category_name: str,
        answers: dict[str, str],
    ) -> None:
        assert interaction.guild is not None
        assert isinstance(interaction.user, discord.Member)
        async with self.bot.db.session() as session:
            panel = await session.get(TicketPanel, panel_id)
            overwrites: dict[discord.Role | discord.Member | discord.Object, discord.PermissionOverwrite] = {
                interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False),
                interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True),
            }
            if interaction.guild.me:
                overwrites[interaction.guild.me] = discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True)
            if panel:
                for rid in json.loads(panel.staff_role_ids_json or "[]"):
                    role = interaction.guild.get_role(int(rid))
                    if role:
                        overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
            parent = interaction.guild.get_channel(panel.category_channel_id) if panel and panel.category_channel_id else None
            cat_ch = parent if isinstance(parent, discord.CategoryChannel) else None

            ch = await interaction.guild.create_text_channel(
                name=f"ticket-{interaction.user.name[:18]}",
                category=cat_ch,
                overwrites=overwrites,
            )
            session.add(
                Ticket(
                    guild_id=interaction.guild.id,
                    channel_id=ch.id,
                    opener_user_id=interaction.user.id,
                    category=category_name,
                    intake_answers_json=json.dumps(answers),
                )
            )
            await self.bot.workflows.dispatch(
                session,
                WorkflowContext(guild=interaction.guild, trigger_type="ticket_opened", member=interaction.user, channel=ch),
            )

        await ch.send(
            f"**{category_name} Ticket** opened by {interaction.user.mention}\n"
            f"**Subject:** {answers.get('subject', '')}\n**Details:** {answers.get('details', '')}",
            view=TicketControlView(self),
        )
        await interaction.response.send_message(f"Ticket created: <#{ch.id}>", ephemeral=True)

    async def _authorize_ticket_channel(self, interaction: discord.Interaction) -> tuple[bool, Ticket | None]:
        """Verify this interaction is inside an open ticket channel and caller is opener or staff."""
        if not isinstance(interaction.channel, discord.TextChannel) or interaction.guild is None:
            await interaction.response.send_message("Run this inside a server text channel.", ephemeral=True)
            return False, None
        async with self.bot.db.session() as session:
            t = (
                await session.execute(
                    select(Ticket).where(Ticket.channel_id == interaction.channel.id, Ticket.status == "open")
                )
            ).scalar_one_or_none()
        if t is None:
            await interaction.response.send_message("This command only works inside an open support ticket channel.", ephemeral=True)
            return False, None
        perms = interaction.user.guild_permissions if isinstance(interaction.user, discord.Member) else discord.Permissions.none()
        is_staff = perms.administrator or perms.manage_guild or perms.manage_channels
        if interaction.user.id != t.opener_user_id and not is_staff:
            await interaction.response.send_message("Only the ticket opener or server staff can manage this ticket.", ephemeral=True)
            return False, None
        return True, t

    async def close_ticket_channel(self, interaction: discord.Interaction, reason: str = "Closed") -> None:
        ok, _ = await self._authorize_ticket_channel(interaction)
        if not ok or not isinstance(interaction.channel, discord.TextChannel) or interaction.guild is None:
            return
        await interaction.response.defer()
        msgs = [m async for m in interaction.channel.history(limit=250, oldest_first=True)]

        md_lines = [f"# Transcript — #{interaction.channel.name} ({reason})\n"]
        html_rows = []
        for m in msgs:
            ts = m.created_at.strftime("%Y-%m-%d %H:%M")
            md_lines.append(f"- **[{ts}] {m.author.display_name}:** {m.content}")
            html_rows.append(
                f"<div><b>[{html.escape(ts)}] {html.escape(m.author.display_name)}:</b> "
                f"{html.escape(m.content)}</div>"
            )

        html_doc = f"<html><body><h2>Transcript: #{html.escape(interaction.channel.name)}</h2>{''.join(html_rows)}</body></html>"
        Path("transcripts").mkdir(parents=True, exist_ok=True)
        Path(f"transcripts/ticket-{interaction.channel.id}.html").write_text(html_doc, encoding="utf-8")

        async with self.bot.db.session() as session:
            t = (await session.execute(select(Ticket).where(Ticket.channel_id == interaction.channel.id))).scalar_one_or_none()
            if t:
                t.status = "closed"
                t.closed_at = datetime.now(UTC)
            panel = (await session.execute(select(TicketPanel).where(TicketPanel.guild_id == interaction.guild.id))).scalars().first()
            log_ch = interaction.guild.get_channel(panel.transcript_channel_id) if panel and panel.transcript_channel_id else None

        if isinstance(log_ch, discord.TextChannel):
            await log_ch.send(
                f"Ticket `#{interaction.channel.name}` closed by {interaction.user.mention} ({reason}).",
                file=discord.File(io.BytesIO(html_doc.encode("utf-8")), filename=f"{interaction.channel.name}.html"),
            )
        await interaction.channel.delete(reason=f"Ticket closed: {reason}")

    ticket_group = app_commands.Group(name="ticket", description="Manage support ticket panels and active tickets.", guild_only=True)

    @ticket_group.command(name="panel", description="Create a support ticket button panel in this channel.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ticket_panel(
        self,
        interaction: discord.Interaction,
        title: str = "Need Help? Open a Ticket",
        categories: str = "Support,Report,Appeal",
        staff_role: discord.Role | None = None,
        transcript_channel: discord.TextChannel | None = None,
    ) -> None:
        assert interaction.guild is not None
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        cat_list = [c.strip() for c in categories.split(",") if c.strip()] or ["Support"]
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, interaction.guild.id, "tickets"):
                await interaction.response.send_message("Tickets module is disabled in `/features`.", ephemeral=True)
                return
            panel = TicketPanel(
                guild_id=interaction.guild.id,
                channel_id=interaction.channel.id,
                title=title,
                description="Pick a category below to open a private support ticket.",
                categories_json=json.dumps(cat_list),
                staff_role_ids_json=json.dumps([staff_role.id] if staff_role else []),
                transcript_channel_id=transcript_channel.id if transcript_channel else None,
            )
            session.add(panel)
            await session.flush()
            panel_id = panel.id

        view = TicketOpenPanelView(self, panel_id, cat_list)
        msg = await interaction.channel.send(f"**{title}**\nPick a category below to talk privately with staff.", view=view)
        async with self.bot.db.session() as session:
            p = await session.get(TicketPanel, panel_id)
            if p:
                p.message_id = msg.id
        await interaction.response.send_message("Ticket panel posted!", ephemeral=True)

    @ticket_group.command(name="add", description="Add a member to this ticket channel.")
    async def ticket_add(self, interaction: discord.Interaction, member: discord.Member) -> None:
        ok, _ = await self._authorize_ticket_channel(interaction)
        if not ok or not isinstance(interaction.channel, discord.TextChannel):
            return
        await interaction.channel.set_permissions(member, view_channel=True, send_messages=True)
        await interaction.response.send_message(f"Added {member.mention} to this ticket.")

    @ticket_group.command(name="remove", description="Remove a member from this ticket channel.")
    async def ticket_remove(self, interaction: discord.Interaction, member: discord.Member) -> None:
        ok, _ = await self._authorize_ticket_channel(interaction)
        if not ok or not isinstance(interaction.channel, discord.TextChannel):
            return
        await interaction.channel.set_permissions(member, overwrite=None)
        await interaction.response.send_message(f"Removed {member.mention} from this ticket.")

    @ticket_group.command(name="close", description="Close this ticket and export its HTML transcript.")
    async def ticket_close(self, interaction: discord.Interaction, reason: str = "Resolved") -> None:
        await self.close_ticket_channel(interaction, reason=reason)


async def setup(bot) -> None:
    await bot.add_cog(TicketsCog(bot))
