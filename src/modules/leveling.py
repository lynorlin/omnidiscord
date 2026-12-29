"""Module #4: Self-Healing Leveling System (Text + Voice XP, PNG Rank Cards, Fix-Roles & Migration)."""

from __future__ import annotations

import io
import json
import random
from datetime import UTC, datetime

import discord
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import func, select

from src.analyzer import diagnose_leveling
from src.db.models import LevelConfig, LevelReward, MemberLevel
from src.db.repository import get_or_create_level_config, is_module_enabled
from src.operator.tools.systems import (
    compute_level_from_xp,
    sync_member_level_roles,
    xp_needed_for_next_level,
)
from src.utils.card_renderer import render_rank_card
from src.utils.permissions import can_bot_manage_role
from src.workflows import WorkflowContext


def _xp_progress_within_level(total_xp: int, base: int, linear: int, offset: int) -> tuple[int, int, int]:
    """Return (level, xp_into_current_level, xp_needed_for_next)."""
    level = 0
    remaining = max(0, total_xp)
    while True:
        needed = xp_needed_for_next_level(level, base, linear, offset)
        if remaining < needed or level >= 500:
            return level, remaining, needed
        remaining -= needed
        level += 1


class LevelingCog(commands.Cog):
    """Text + Voice XP, PNG Rank Cards, leaderboards, and self-healing repair tools."""

    def __init__(self, bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if not self.voice_xp_tick.is_running():
            self.voice_xp_tick.start()

    async def cog_unload(self) -> None:
        if self.voice_xp_tick.is_running():
            self.voice_xp_tick.cancel()

    @app_commands.command(name="rank", description="View your (or someone else's) PNG level rank card.")
    @app_commands.guild_only()
    async def rank_cmd(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        assert interaction.guild is not None
        target = member or interaction.user
        assert isinstance(target, discord.Member)

        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, interaction.guild.id, "leveling"):
                await interaction.response.send_message("Leveling is disabled in `/features`.", ephemeral=True)
                return
            cfg = await get_or_create_level_config(session, interaction.guild.id)
            row = await session.get(MemberLevel, (interaction.guild.id, target.id))
            total_xp = row.total_xp if row else 0
            accent = row.rank_card_color if row else "#5865F2"
            rank_stmt = select(func.count(MemberLevel.user_id)).where(
                MemberLevel.guild_id == interaction.guild.id,
                MemberLevel.total_xp > total_xp,
            )
            rank_num = int((await session.execute(rank_stmt)).scalar_one() or 0) + 1

        lvl, curr, needed = _xp_progress_within_level(total_xp, cfg.formula_base, cfg.formula_linear, cfg.formula_offset)
        png = render_rank_card(target.display_name, lvl, rank_num, curr, needed, total_xp, accent)
        await interaction.response.send_message(file=discord.File(io.BytesIO(png), filename="rank.png"))

    @app_commands.command(name="leaderboard", description="View the server XP leaderboard.")
    @app_commands.guild_only()
    async def leaderboard_cmd(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            stmt = (
                select(MemberLevel)
                .where(MemberLevel.guild_id == interaction.guild.id)
                .order_by(MemberLevel.total_xp.desc())
                .limit(10)
            )
            rows = list((await session.execute(stmt)).scalars().all())
        if not rows:
            await interaction.response.send_message("Nobody has earned XP yet — start chatting!", ephemeral=True)
            return
        lines = []
        for idx, r in enumerate(rows, start=1):
            m = interaction.guild.get_member(r.user_id)
            name = m.display_name if m else f"User {r.user_id}"
            lines.append(f"`#{idx}` **{name}** — Level `{r.level}` ({r.total_xp:,} XP)")
        await interaction.response.send_message("**Server XP Leaderboard**\n" + "\n".join(lines))

    level_group = app_commands.Group(
        name="level",
        description="Configure, diagnose, and repair this server's leveling system.",
        guild_only=True,
    )

    @level_group.command(name="diagnose", description="Check for broken reward roles, hierarchy issues, or desynced members.")
    async def level_diagnose(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        bot_member = interaction.guild.me
        if bot_member is None:
            await interaction.response.send_message("Bot member not ready.", ephemeral=True)
            return
        async with self.bot.db.session() as session:
            enabled = await is_module_enabled(session, interaction.guild.id, "leveling")
            cfg = await session.get(LevelConfig, interaction.guild.id)
            rewards = list(
                (await session.execute(select(LevelReward).where(LevelReward.guild_id == interaction.guild.id))).scalars().all()
            )
            members = list(
                (await session.execute(select(MemberLevel).where(MemberLevel.guild_id == interaction.guild.id))).scalars().all()
            )
        report = diagnose_leveling(interaction.guild, bot_member, enabled, cfg, rewards, members)
        await interaction.response.send_message(report.to_markdown()[:1950], ephemeral=True)

    @level_group.command(name="fix-roles", description="Sync missing or outdated level reward roles across all members.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def level_fix_roles(self, interaction: discord.Interaction, remove_unearned: bool = False) -> None:
        assert interaction.guild is not None
        bot_member = interaction.guild.me
        if bot_member is None:
            await interaction.response.send_message("Bot member not ready.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        async with self.bot.db.session() as session:
            cfg = await get_or_create_level_config(session, interaction.guild.id)
            rewards = list(
                (await session.execute(select(LevelReward).where(LevelReward.guild_id == interaction.guild.id))).scalars().all()
            )
            rows = list(
                (await session.execute(select(MemberLevel).where(MemberLevel.guild_id == interaction.guild.id))).scalars().all()
            )
            fixed = 0
            for r in rows:
                member = interaction.guild.get_member(r.user_id)
                if member and not member.bot:
                    changed = await sync_member_level_roles(
                        interaction.guild, bot_member, member, r.level, rewards, cfg.stack_roles, remove_unearned
                    )
                    if changed > 0:
                        fixed += 1
        await interaction.followup.send(f"Done — synced level reward roles for `{fixed}` member(s).")

    @level_group.command(name="recalculate", description="Recalculate everyone's level from total XP and sync roles.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def level_recalculate(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        bot_member = interaction.guild.me
        await interaction.response.defer(thinking=True)
        async with self.bot.db.session() as session:
            cfg = await get_or_create_level_config(session, interaction.guild.id)
            rewards = list(
                (await session.execute(select(LevelReward).where(LevelReward.guild_id == interaction.guild.id))).scalars().all()
            )
            rows = list(
                (await session.execute(select(MemberLevel).where(MemberLevel.guild_id == interaction.guild.id))).scalars().all()
            )
            changed_lvls = 0
            for r in rows:
                new_lvl = compute_level_from_xp(r.total_xp, cfg.formula_base, cfg.formula_linear, cfg.formula_offset)
                if new_lvl != r.level:
                    r.level = new_lvl
                    changed_lvls += 1
                member = interaction.guild.get_member(r.user_id)
                if member and not member.bot and bot_member:
                    await sync_member_level_roles(
                        interaction.guild, bot_member, member, r.level, rewards, cfg.stack_roles, True
                    )
        await interaction.followup.send(f"Recalculated `{len(rows)}` member(s) (`{changed_lvls}` level updates) and synced roles.")

    @level_group.command(name="set-reward", description="Assign a role reward to a level milestone.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def level_set_reward(self, interaction: discord.Interaction, level: int, role: discord.Role) -> None:
        assert interaction.guild is not None
        bot_member = interaction.guild.me
        if bot_member:
            ok, msg = can_bot_manage_role(bot_member, role)
            if not ok:
                await interaction.response.send_message(msg, ephemeral=True)
                return
        async with self.bot.db.session() as session:
            stmt = select(LevelReward).where(
                LevelReward.guild_id == interaction.guild.id,
                LevelReward.level_required == level,
            )
            existing = (await session.execute(stmt)).scalar_one_or_none()
            if existing is None:
                session.add(LevelReward(guild_id=interaction.guild.id, level_required=level, role_id=role.id))
            else:
                existing.role_id = role.id
        await interaction.response.send_message(f"Level `{level}` now unlocks `@{role.name}`.", ephemeral=True)

    @level_group.command(name="import-from-roles", description="Migrate from another bot by seeding member XP from existing reward roles.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def level_import_roles(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        await interaction.response.defer(thinking=True)
        async with self.bot.db.session() as session:
            cfg = await get_or_create_level_config(session, interaction.guild.id)
            rewards = list(
                (await session.execute(select(LevelReward).where(LevelReward.guild_id == interaction.guild.id))).scalars().all()
            )
            if not rewards:
                await interaction.followup.send("Set up `/level set-reward` milestones first so I know which roles map to which levels.")
                return
            seeded = 0
            for member in interaction.guild.members:
                if member.bot:
                    continue
                member_role_ids = {r.id for r in member.roles}
                best_lvl = max((rw.level_required for rw in rewards if rw.role_id in member_role_ids), default=0)
                if best_lvl <= 0:
                    continue
                needed_total = sum(
                    xp_needed_for_next_level(lvl_i, cfg.formula_base, cfg.formula_linear, cfg.formula_offset)
                    for lvl_i in range(best_lvl)
                )
                row = await session.get(MemberLevel, (interaction.guild.id, member.id))
                if row is None:
                    row = MemberLevel(guild_id=interaction.guild.id, user_id=member.id, total_xp=0, level=0)
                    session.add(row)
                if row.total_xp < needed_total:
                    row.total_xp = needed_total
                    row.level = best_lvl
                    seeded += 1
        await interaction.followup.send(f"Migrated `{seeded}` member(s) from their existing level roles.")

    @level_group.command(name="set-xp", description="Directly set a member's total XP (and update their level/roles).")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def level_set_xp(self, interaction: discord.Interaction, member: discord.Member, xp: int) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            cfg = await get_or_create_level_config(session, interaction.guild.id)
            row = await session.get(MemberLevel, (interaction.guild.id, member.id))
            if row is None:
                row = MemberLevel(guild_id=interaction.guild.id, user_id=member.id, total_xp=0, level=0)
                session.add(row)
            row.total_xp = max(0, xp)
            row.level = compute_level_from_xp(row.total_xp, cfg.formula_base, cfg.formula_linear, cfg.formula_offset)
            rewards = list(
                (await session.execute(select(LevelReward).where(LevelReward.guild_id == interaction.guild.id))).scalars().all()
            )
            if interaction.guild.me:
                await sync_member_level_roles(
                    interaction.guild, interaction.guild.me, member, row.level, rewards, cfg.stack_roles, True
                )
        await interaction.response.send_message(f"Set {member.display_name} to `{xp:,}` XP (Level `{row.level}`).", ephemeral=True)

    @level_group.command(name="export", description="Export all server XP, levels, and rewards as portable JSON (no lock-in).")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def level_export(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            rows = list(
                (await session.execute(select(MemberLevel).where(MemberLevel.guild_id == interaction.guild.id)))
                .scalars()
                .all()
            )
            rewards = list(
                (await session.execute(select(LevelReward).where(LevelReward.guild_id == interaction.guild.id)))
                .scalars()
                .all()
            )
        payload = {
            "guild_id": interaction.guild.id,
            "guild_name": interaction.guild.name,
            "rewards": [{"level": r.level_required, "role_id": r.role_id} for r in rewards],
            "members": [
                {
                    "user_id": m.user_id,
                    "total_xp": m.total_xp,
                    "text_xp": m.text_xp,
                    "voice_xp": m.voice_xp,
                    "level": m.level,
                    "messages_count": m.messages_count,
                    "voice_minutes": m.voice_minutes,
                }
                for m in rows
            ],
        }
        raw = json.dumps(payload, indent=2).encode("utf-8")
        await interaction.response.send_message(
            f"Exported `{len(rows)}` member records.",
            file=discord.File(io.BytesIO(raw), filename=f"levels-{interaction.guild.id}.json"),
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None or not isinstance(message.author, discord.Member):
            return
        if message.content.startswith(self.bot.settings.default_prefix):
            return

        now = datetime.now(UTC)
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, message.guild.id, "leveling"):
                return
            cfg = await get_or_create_level_config(session, message.guild.id)
            if len(message.content.strip()) < cfg.min_message_chars:
                return
            ignored_ch = set(json.loads(cfg.ignored_channel_ids_json or "[]"))
            ignored_roles = set(json.loads(cfg.ignored_role_ids_json or "[]"))
            if message.channel.id in ignored_ch or ({r.id for r in message.author.roles} & ignored_roles):
                return

            row = await session.get(MemberLevel, (message.guild.id, message.author.id))
            if row is None:
                row = MemberLevel(
                    guild_id=message.guild.id, user_id=message.author.id,
                    total_xp=0, text_xp=0, voice_xp=0, level=0, messages_count=0, voice_minutes=0
                )
                session.add(row)

            if row.last_xp_at is not None:
                last = row.last_xp_at if row.last_xp_at.tzinfo else row.last_xp_at.replace(tzinfo=UTC)
                if (now - last).total_seconds() < cfg.cooldown_sec:
                    return

            mult = cfg.global_multiplier
            role_mults = json.loads(cfg.role_multipliers_json or "{}")
            for role in message.author.roles:
                if str(role.id) in role_mults:
                    mult = max(mult, float(role_mults[str(role.id)]))

            gained = int(random.randint(cfg.xp_min, max(cfg.xp_min, cfg.xp_max)) * mult)
            row.total_xp += gained
            row.text_xp += gained
            row.messages_count += 1
            row.last_xp_at = now
            new_lvl = compute_level_from_xp(row.total_xp, cfg.formula_base, cfg.formula_linear, cfg.formula_offset)
            leveled_up = new_lvl > row.level
            row.level = new_lvl
            await session.flush()

            if leveled_up:
                rewards = list(
                    (await session.execute(select(LevelReward).where(LevelReward.guild_id == message.guild.id))).scalars().all()
                )
                if message.guild.me:
                    await sync_member_level_roles(
                        message.guild, message.guild.me, message.author, new_lvl, rewards, cfg.stack_roles, False
                    )
                target_ch = (
                    message.guild.get_channel(cfg.announce_channel_id)
                    if cfg.announce_channel_id
                    else message.channel
                )
                if isinstance(target_ch, (discord.TextChannel, discord.Thread)):
                    text = cfg.announce_template.replace("{mention}", message.author.mention).replace(
                        "{level}", str(new_lvl)
                    )
                    await target_ch.send(text)
                await self.bot.workflows.dispatch(
                    session,
                    WorkflowContext(
                        guild=message.guild,
                        trigger_type="level_up",
                        member=message.author,
                        channel=message.channel,
                        member_level=new_lvl,
                    ),
                )

    @tasks.loop(minutes=1)
    async def voice_xp_tick(self) -> None:
        async with self.bot.db.session() as session:
            for guild in self.bot.guilds:
                if not await is_module_enabled(session, guild.id, "leveling"):
                    continue
                cfg = await get_or_create_level_config(session, guild.id)
                if cfg.voice_xp_per_min <= 0:
                    continue
                for vc in guild.voice_channels:
                    if guild.afk_channel and vc.id == guild.afk_channel.id:
                        continue
                    active_humans = [
                        m
                        for m in vc.members
                        if not m.bot and m.voice and not m.voice.self_deaf and not m.voice.deaf and not m.voice.self_mute
                    ]
                    if len(active_humans) < 2:
                        continue
                    for m in active_humans:
                        row = await session.get(MemberLevel, (guild.id, m.id))
                        if row is None:
                            row = MemberLevel(
                                guild_id=guild.id, user_id=m.id,
                                total_xp=0, text_xp=0, voice_xp=0, level=0, messages_count=0, voice_minutes=0
                            )
                            session.add(row)
                        row.total_xp += cfg.voice_xp_per_min
                        row.voice_xp += cfg.voice_xp_per_min
                        row.voice_minutes += 1
                        row.level = compute_level_from_xp(
                            row.total_xp, cfg.formula_base, cfg.formula_linear, cfg.formula_offset
                        )

    @voice_xp_tick.before_loop
    async def before_voice_tick(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot) -> None:
    await bot.add_cog(LevelingCog(bot))
