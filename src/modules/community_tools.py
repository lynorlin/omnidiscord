"""Modules #13, #14, #15, #16, #19, #23: Tags, AutoResponder, Message Builder, Invites, Birthdays, Blueprints, Rep."""

from __future__ import annotations

import io
import json
import re
from datetime import UTC, datetime, timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import func, select

from src.db.models import AutoResponder, Birthday, CustomTag, GuildModule, InviteTracking, ReputationLog
from src.db.repository import get_or_create_guild, is_module_enabled
from src.operator.tools.configs_workflows import BLUEPRINT_LAYOUTS
from src.utils.card_renderer import render_banner_card


class MessageBuilderModal(discord.ui.Modal, title="Visual Card Builder"):
    card_title = discord.ui.TextInput(label="Card Title", max_length=120)
    card_body = discord.ui.TextInput(label="Card Body (Markdown supported)", style=discord.TextStyle.paragraph, max_length=2000)
    accent_hex = discord.ui.TextInput(label="Accent Hex Color", default="#5865F2", max_length=7)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        try:
            col = discord.Colour(int(str(self.accent_hex).lstrip("#"), 16))
        except ValueError:
            col = discord.Colour.blurple()
        view = discord.ui.LayoutView()
        view.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"## {self.card_title}"),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay(str(self.card_body)),
                accent_colour=col,
            )
        )
        await interaction.channel.send(view=view)
        await interaction.response.send_message("Posted your Components V2 card!", ephemeral=True)


class CommunityToolsCog(commands.Cog):
    """Tags, AutoResponders, Message Builder, Invite Tracker, Birthdays, Blueprints, and Reputation."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self._invite_cache: dict[int, dict[str, int]] = {}
        self._ar_cooldowns: dict[tuple[int, int], float] = {}

    async def cog_unload(self) -> None:
        if self.birthday_loop.is_running():
            self.birthday_loop.cancel()

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if not self.birthday_loop.is_running():
            self.birthday_loop.start()
        for guild in self.bot.guilds:
            try:
                invs = await guild.invites()
                self._invite_cache[guild.id] = {i.code: (i.uses or 0) for i in invs}
            except discord.HTTPException:
                pass

    # --- Tags & Auto-Responders ---
    tag_group = app_commands.Group(name="tag", description="Create and use custom server text snippets.", guild_only=True)

    @tag_group.command(name="get", description="Post a saved server tag.")
    async def tag_get(self, interaction: discord.Interaction, name: str) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            t = (
                await session.execute(
                    select(CustomTag).where(CustomTag.guild_id == interaction.guild.id, CustomTag.name == name.lower())
                )
            ).scalar_one_or_none()
            if t is None:
                await interaction.response.send_message(f"Tag `{name}` not found.", ephemeral=True)
                return
            t.uses += 1
            text = t.content
        await interaction.response.send_message(text)

    @tag_group.command(name="create", description="Save a custom tag snippet.")
    @app_commands.checks.has_permissions(manage_messages=True)
    async def tag_create(self, interaction: discord.Interaction, name: str, content: str) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            t = (
                await session.execute(
                    select(CustomTag).where(CustomTag.guild_id == interaction.guild.id, CustomTag.name == name.lower())
                )
            ).scalar_one_or_none()
            if t is None:
                session.add(CustomTag(guild_id=interaction.guild.id, name=name.lower(), content=content, author_id=interaction.user.id))
            else:
                t.content = content
        await interaction.response.send_message(f"Saved tag `{name.lower()}`.", ephemeral=True)

    @app_commands.command(name="autoresponder-add", description="Add an automatic keyword or regex reply.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(
        match_type=[
            app_commands.Choice(name="Contains", value="contains"),
            app_commands.Choice(name="Exact", value="exact"),
            app_commands.Choice(name="Regex", value="regex"),
        ]
    )
    async def autoresponder_add(
        self, interaction: discord.Interaction, trigger: str, response: str, match_type: str = "contains", cooldown_sec: int = 10
    ) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            session.add(
                AutoResponder(
                    guild_id=interaction.guild.id,
                    trigger_pattern=trigger,
                    match_type=match_type,
                    response_template=response,
                    cooldown_sec=max(0, cooldown_sec),
                )
            )
        await interaction.response.send_message(f"Added auto-responder for `{trigger}`.", ephemeral=True)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return
        import time

        now = time.monotonic()
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, message.guild.id, "tags"):
                return
            rules = list(
                (
                    await session.execute(
                        select(AutoResponder).where(AutoResponder.guild_id == message.guild.id, AutoResponder.enabled.is_(True))
                    )
                )
                .scalars()
                .all()
            )
        lowered = message.content.lower()
        for rule in rules:
            key = (message.channel.id, rule.id)
            if (now - self._ar_cooldowns.get(key, 0.0)) < rule.cooldown_sec:
                continue
            matched = False
            if rule.match_type == "exact" and lowered == rule.trigger_pattern.lower() or rule.match_type == "contains" and rule.trigger_pattern.lower() in lowered or rule.match_type == "regex" and re.search(rule.trigger_pattern, message.content, re.IGNORECASE):
                matched = True
            if matched:
                self._ar_cooldowns[key] = now
                out = (
                    rule.response_template.replace("{user}", message.author.mention)
                    .replace("{server}", message.guild.name)
                    .replace("{channel}", f"<#{message.channel.id}>")
                )
                await message.channel.send(out[:1900])
                break

    # --- Visual Message Builder ---
    @app_commands.command(name="message-builder", description="Visually build and post a clean Components V2 card.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_messages=True)
    async def message_builder_cmd(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(MessageBuilderModal())

    # --- Invite Tracker ---
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        used_code = "unknown"
        inviter_id: int | None = None
        try:
            new_invs = await member.guild.invites()
            old_map = self._invite_cache.get(member.guild.id, {})
            for inv in new_invs:
                if (inv.uses or 0) > old_map.get(inv.code, 0):
                    used_code = inv.code
                    inviter_id = inv.inviter.id if inv.inviter else None
                    break
            self._invite_cache[member.guild.id] = {i.code: (i.uses or 0) for i in new_invs}
        except discord.HTTPException:
            pass

        is_alt = (datetime.now(UTC) - member.created_at) < timedelta(days=3)
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, member.guild.id, "invites"):
                return
            session.add(
                InviteTracking(
                    guild_id=member.guild.id,
                    member_id=member.id,
                    inviter_id=inviter_id,
                    invite_code=used_code,
                    is_fake_or_alt=is_alt,
                )
            )
            mod_row = await session.get(GuildModule, (member.guild.id, "invites"))
            log_id = json.loads(mod_row.config_json or "{}").get("log_channel_id") if mod_row else None
        if log_id:
            ch = member.guild.get_channel(int(log_id))
            if isinstance(ch, discord.TextChannel):
                alt_flag = " **[NEW ALT <3d]**" if is_alt else ""
                inv_txt = f"<@{inviter_id}>" if inviter_id else "unknown"
                await ch.send(f"{member.mention} joined via `{used_code}` (invited by {inv_txt}){alt_flag}.")

    @app_commands.command(name="invites", description="Check invite leaderboard or a member's invite count.")
    @app_commands.guild_only()
    async def invites_cmd(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        assert interaction.guild is not None
        target = member or interaction.user
        async with self.bot.db.session() as session:
            valid = int(
                (
                    await session.execute(
                        select(func.count(InviteTracking.member_id)).where(
                            InviteTracking.guild_id == interaction.guild.id,
                            InviteTracking.inviter_id == target.id,
                            InviteTracking.left_server.is_(False),
                            InviteTracking.is_fake_or_alt.is_(False),
                        )
                    )
                ).scalar_one()
                or 0
            )
        await interaction.response.send_message(f"**{target.display_name}** has `{valid}` verified server invites.")

    # --- Birthdays ---
    @app_commands.command(name="birthday", description="Register your birthday so the server can celebrate you.")
    @app_commands.guild_only()
    async def birthday_cmd(
        self,
        interaction: discord.Interaction,
        month: app_commands.Range[int, 1, 12],
        day: app_commands.Range[int, 1, 31],
    ) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            row = await session.get(Birthday, (interaction.guild.id, interaction.user.id))
            if row is None:
                session.add(Birthday(guild_id=interaction.guild.id, user_id=interaction.user.id, month=month, day=day))
            else:
                row.month = month
                row.day = day
        await interaction.response.send_message(f"Saved your birthday as `{month:02d}/{day:02d}`!", ephemeral=True)

    @tasks.loop(hours=6)
    async def birthday_loop(self) -> None:
        now = datetime.now(UTC)
        async with self.bot.db.session() as session:
            rows = list(
                (
                    await session.execute(
                        select(Birthday).where(Birthday.month == now.month, Birthday.day == now.day)
                    )
                )
                .scalars()
                .all()
            )
            for b in rows:
                if b.last_celebrated_year == now.year:
                    continue
                guild = self.bot.get_guild(b.guild_id)
                if guild is None:
                    continue
                member = guild.get_member(b.user_id)
                if member is None:
                    continue
                mod = await session.get(GuildModule, (guild.id, "birthdays"))
                cfg = json.loads(mod.config_json or "{}") if mod else {}
                ch_id = cfg.get("announce_channel_id")
                ch = guild.get_channel(int(ch_id)) if ch_id else (await get_or_create_guild(session, guild.id)).welcome_channel_id
                if isinstance(ch, int):
                    ch = guild.get_channel(ch)
                if isinstance(ch, discord.TextChannel):
                    png = render_banner_card(
                        f"Happy Birthday, {member.display_name}!",
                        f"Wishing you an awesome day from {guild.name}",
                        f"{now.strftime('%B %d')}",
                        "#FEE75C",
                    )
                    await ch.send(f"Happy Birthday {member.mention}!", file=discord.File(io.BytesIO(png), filename="birthday.png"))
                b.last_celebrated_year = now.year

    @birthday_loop.before_loop
    async def before_bday(self) -> None:
        await self.bot.wait_until_ready()

    # --- Server Blueprints ---
    @app_commands.command(name="blueprint", description="Preview or apply a full server channel & role blueprint.")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.choices(
        template=[
            app_commands.Choice(name="Gaming Community", value="gaming"),
            app_commands.Choice(name="Creator / Streamer Hub", value="creator"),
            app_commands.Choice(name="Coding & Open-Source Support", value="coding_support"),
            app_commands.Choice(name="Chill Hangout Lounge", value="hangout"),
            app_commands.Choice(name="Private Friends Spot", value="friends_private"),
        ]
    )
    async def blueprint_cmd(self, interaction: discord.Interaction, template: str, apply_now: bool = False) -> None:
        assert interaction.guild is not None
        bp = BLUEPRINT_LAYOUTS[template]
        if not apply_now:
            cats = "\n".join(f"• **{k}**: {', '.join(v)}" for k, v in bp["categories"].items())  # type: ignore[attr-defined]
            await interaction.response.send_message(
                f"**Blueprint Preview: {template}**\nRoles: {', '.join(bp['roles'])}\n{cats}\n\n"  # type: ignore[arg-type]
                "Re-run with `apply_now:True` (or tell `/do`) to create these!",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        from src.operator.schemas import ApplyServerBlueprintArgs
        from src.operator.tools.common import ExecutionContext
        from src.operator.tools.configs_workflows import handle_apply_server_blueprint

        assert isinstance(interaction.user, discord.Member)
        assert interaction.guild.me is not None
        async with self.bot.db.session() as session:
            ctx = ExecutionContext(interaction.guild, interaction.user, interaction.guild.me, session, self.bot)
            res = await handle_apply_server_blueprint(ctx, ApplyServerBlueprintArgs(blueprint_name=template))  # type: ignore[arg-type]
        await interaction.followup.send(res.message, ephemeral=True)

    # --- Reputation & Vouches ---
    @app_commands.command(name="rep", description="Give reputation (+1) to a helpful member.")
    @app_commands.guild_only()
    async def rep_cmd(self, interaction: discord.Interaction, member: discord.Member, reason: str = "Helpful member") -> None:
        assert interaction.guild is not None
        if member.bot or member.id == interaction.user.id:
            await interaction.response.send_message("Pick another human member to vouch for.", ephemeral=True)
            return
        async with self.bot.db.session() as session:
            session.add(
                ReputationLog(
                    guild_id=interaction.guild.id,
                    from_user_id=interaction.user.id,
                    to_user_id=member.id,
                    amount=1,
                    reason=reason[:300],
                )
            )
            total = int(
                (
                    await session.execute(
                        select(func.coalesce(func.sum(ReputationLog.amount), 0)).where(
                            ReputationLog.guild_id == interaction.guild.id,
                            ReputationLog.to_user_id == member.id,
                        )
                    )
                ).scalar_one()
                or 0
            )
        await interaction.response.send_message(f"Gave `+1 rep` to {member.mention} (total `{total}`) — *{reason}*.")


async def setup(bot) -> None:
    await bot.add_cog(CommunityToolsCog(bot))
