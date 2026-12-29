"""Modules #17, #18, #20, #21, #24, #25, #26: Giveaways, Starboard, Suggestions, QOTD, Forums, AutoPublish, Events, Social, Sticky, AFK, Reminders, Analytics & Backups."""

from __future__ import annotations

import contextlib
import json
import random
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta

import discord
import feedparser
import httpx
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import func, select

from src.db.models import (
    ForumRule,
    Giveaway,
    GuildModule,
    ScheduledJob,
    ServerAnalyticsDaily,
    SocialFeed,
    StarboardPost,
    StickyMessage,
    Suggestion,
)
from src.db.repository import is_module_enabled
from src.operator.snapshot import save_snapshot
from src.utils import parse_duration
from src.utils.rate_limiter import ChannelEditLimiter


class GiveawayJoinView(discord.ui.View):
    def __init__(self, giveaway_id: int, session_maker) -> None:
        super().__init__(timeout=None)
        self.giveaway_id = giveaway_id
        self.session_maker = session_maker

    @discord.ui.button(label="Enter Giveaway", style=discord.ButtonStyle.success, emoji="🎉", custom_id="gw_enter")
    async def enter(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        async with self.session_maker() as session:
            gw = await session.get(Giveaway, self.giveaway_id)
            if gw is None or gw.ended:
                await interaction.response.send_message("This giveaway already ended.", ephemeral=True)
                return
            parts = set(json.loads(gw.participants_json or "[]"))
            if interaction.user.id in parts:
                await interaction.response.send_message("You're already entered!", ephemeral=True)
                return
            parts.add(interaction.user.id)
            gw.participants_json = json.dumps(list(parts))
        await interaction.response.send_message("You're in! Good luck.", ephemeral=True)


class ForumSolveView(discord.ui.View):
    def __init__(self, solved_tag_name: str = "Solved", lock_on_solve: bool = True) -> None:
        super().__init__(timeout=None)
        self.solved_tag_name = solved_tag_name
        self.lock_on_solve = lock_on_solve

    @discord.ui.button(label="Mark Solved", style=discord.ButtonStyle.success, emoji="✅", custom_id="forum_mark_solved")
    async def mark_solved(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not isinstance(interaction.channel, discord.Thread):
            return
        parent = interaction.channel.parent
        tags = list(interaction.channel.applied_tags)
        if isinstance(parent, discord.ForumChannel):
            match = next((t for t in parent.available_tags if t.name.lower() == self.solved_tag_name.lower()), None)
            if match and match not in tags:
                tags.append(match)
        button.disabled = True
        button.label = "Solved"
        await interaction.response.edit_message(view=self)
        await interaction.channel.edit(applied_tags=tags[:5], locked=self.lock_on_solve)
        await interaction.followup.send(f"Marked solved by {interaction.user.mention}.")


class EngagementCog(commands.Cog):
    """Giveaways, Polls, Starboard, Suggestions, QOTD, Forums, Social Feeds, Sticky, AFK, Reminders, Analytics & Backups."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self._afk_users: dict[tuple[int, int], str] = {}
        self._msg_spikes: dict[int, deque[float]] = defaultdict(deque)
        self._vc_stats_limiter = ChannelEditLimiter()

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if not self.periodic_jobs_loop.is_running():
            self.periodic_jobs_loop.start()

    async def cog_unload(self) -> None:
        if self.periodic_jobs_loop.is_running():
            self.periodic_jobs_loop.cancel()

    # --- Giveaways & Native Polls ---
    @app_commands.command(name="giveaway", description="Start a timed giveaway with an instant Join button.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def giveaway_cmd(
        self, interaction: discord.Interaction, prize: str, duration: str = "1h", winners: int = 1
    ) -> None:
        assert interaction.guild is not None
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        secs = parse_duration(duration) or 3600
        ends_at = datetime.now(UTC) + timedelta(seconds=secs)
        async with self.bot.db.session() as session:
            gw = Giveaway(
                guild_id=interaction.guild.id,
                channel_id=interaction.channel.id,
                host_id=interaction.user.id,
                prize=prize,
                winner_count=max(1, winners),
                ends_at=ends_at,
            )
            session.add(gw)
            await session.flush()
            gw_id = gw.id
        msg = await interaction.channel.send(
            f"**GIVEAWAY: {prize}**\nWinners: `{winners}` · Ends <t:{int(ends_at.timestamp())}:R>\nClick below to enter!",
            view=GiveawayJoinView(gw_id, self.bot.db.session),
        )
        async with self.bot.db.session() as session:
            g = await session.get(Giveaway, gw_id)
            if g:
                g.message_id = msg.id
        await interaction.response.send_message("Giveaway started!", ephemeral=True)

    @app_commands.command(name="poll", description="Create a clean Native Discord Poll.")
    @app_commands.guild_only()
    async def poll_cmd(
        self, interaction: discord.Interaction, question: str, options_csv: str, hours: int = 24
    ) -> None:
        opts = [o.strip()[:55] for o in options_csv.split(",") if o.strip()][:10]
        if len(opts) < 2:
            await interaction.response.send_message("Give at least 2 comma-separated options.", ephemeral=True)
            return
        poll = discord.Poll(question=question[:300], duration=timedelta(hours=max(1, min(768, hours))))
        for o in opts:
            poll.add_answer(text=o)
        await interaction.response.send_message(poll=poll)

    # --- Starboard ---
    @app_commands.command(name="starboard-setup", description="Set the #starboard channel and required star count.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def starboard_setup(self, interaction: discord.Interaction, channel: discord.TextChannel, threshold: int = 3) -> None:
        assert interaction.guild is not None
        from src.db.repository import set_module_enabled

        async with self.bot.db.session() as session:
            await set_module_enabled(
                session,
                interaction.guild.id,
                "engagement",
                True,
                {"starboard_channel_id": channel.id, "starboard_threshold": max(1, threshold)},
            )
        await interaction.response.send_message(f"Starboard set to <#{channel.id}> (`{threshold}` ⭐).", ephemeral=True)

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        if payload.guild_id is None or str(payload.emoji) != "⭐":
            return
        async with self.bot.db.session() as session:
            mod = await session.get(GuildModule, (payload.guild_id, "engagement"))
            cfg = json.loads(mod.config_json or "{}") if mod else {}
            sb_id = cfg.get("starboard_channel_id")
            thresh = int(cfg.get("starboard_threshold", 3))
            if not sb_id or payload.channel_id == int(sb_id):
                return
            guild = self.bot.get_guild(payload.guild_id)
            ch = guild.get_channel(payload.channel_id) if guild else None
            sb_ch = guild.get_channel(int(sb_id)) if guild else None
            if not isinstance(ch, discord.TextChannel) or not isinstance(sb_ch, discord.TextChannel):
                return
            msg = await ch.fetch_message(payload.message_id)
            if msg.author.id == payload.user_id:
                return
            star_react = next((r for r in msg.reactions if str(r.emoji) == "⭐"), None)
            count = star_react.count if star_react else 1
            if count < thresh:
                return
            existing = await session.get(StarboardPost, (payload.guild_id, msg.id))
            text = f"⭐ **{count}** · <#{ch.id}> · [Jump]({msg.jump_url})\n**{msg.author.display_name}:** {msg.content[:1500]}"
            if existing is None:
                posted = await sb_ch.send(text)
                session.add(StarboardPost(guild_id=payload.guild_id, source_message_id=msg.id, starboard_message_id=posted.id, star_count=count))
            else:
                existing.star_count = count
                try:
                    sb_msg = await sb_ch.fetch_message(existing.starboard_message_id)
                    await sb_msg.edit(content=text)
                except discord.HTTPException:
                    pass

    # --- Suggestions & QOTD ---
    @app_commands.command(name="suggest", description="Post an idea with automatic discussion thread and voting.")
    @app_commands.guild_only()
    async def suggest_cmd(self, interaction: discord.Interaction, idea: str) -> None:
        assert interaction.guild is not None
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        await interaction.response.send_message("Posting your suggestion...", ephemeral=True)
        msg = await interaction.channel.send(
            f"**Suggestion from {interaction.user.mention}** (`Pending`)\n> {idea[:1500]}"
        )
        await msg.add_reaction("👍")
        await msg.add_reaction("👎")
        await msg.create_thread(name=f"Idea: {idea[:50]}")
        async with self.bot.db.session() as session:
            session.add(
                Suggestion(
                    guild_id=interaction.guild.id,
                    channel_id=interaction.channel.id,
                    message_id=msg.id,
                    author_id=interaction.user.id,
                    content=idea,
                )
            )

    @app_commands.command(name="qotd", description="Post a Question of the Day right now.")
    @app_commands.guild_only()
    async def qotd_cmd(self, interaction: discord.Interaction) -> None:
        questions = [
            "What's a small habit that weirdly improved your week?",
            "If you could wipe one game or movie from memory and replay/rewatch it fresh, which one?",
            "What's an unpopular food opinion you'll defend forever?",
            "What project, game, or skill are you putting hours into lately?",
        ]
        await interaction.response.send_message(f"**Question of the Day:** {random.choice(questions)}")

    # --- Sticky, AFK, Reminders, Auto-Publish, Auto-Slowmode & Forum Solver ---
    @app_commands.command(name="sticky", description="Keep a sticky note pinned at the bottom of this channel.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_messages=True)
    async def sticky_cmd(self, interaction: discord.Interaction, content: str, every_n_messages: int = 5) -> None:
        assert interaction.guild is not None
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        async with self.bot.db.session() as session:
            row = await session.get(StickyMessage, interaction.channel.id)
            if row is None:
                row = StickyMessage(guild_id=interaction.guild.id, channel_id=interaction.channel.id, content=content, message_interval=max(1, every_n_messages))
                session.add(row)
            else:
                row.content = content
                row.message_interval = max(1, every_n_messages)
        await interaction.response.send_message("Sticky message configured for this channel.", ephemeral=True)

    @app_commands.command(name="afk", description="Set your AFK status so people pinging you get a heads-up.")
    @app_commands.guild_only()
    async def afk_cmd(self, interaction: discord.Interaction, reason: str = "BRB") -> None:
        assert interaction.guild is not None
        self._afk_users[(interaction.guild.id, interaction.user.id)] = reason[:120]
        await interaction.response.send_message(f"Set you as AFK: *{reason}*", ephemeral=True)

    @app_commands.command(name="remind", description="Set a personal reminder (e.g. '30m check oven', '2h stream').")
    async def remind_cmd(self, interaction: discord.Interaction, in_time: str, what: str) -> None:
        secs = parse_duration(in_time)
        if secs is None:
            await interaction.response.send_message("Use durations like `10m`, `2h`, `1d`.", ephemeral=True)
            return
        run_at = datetime.now(UTC) + timedelta(seconds=secs)
        async with self.bot.db.session() as session:
            session.add(
                ScheduledJob(
                    guild_id=interaction.guild_id or 0,
                    job_type="reminder",
                    channel_id=interaction.channel_id,
                    user_id=interaction.user.id,
                    run_at=run_at,
                    payload_json=json.dumps({"text": what[:500]}),
                )
            )
        await interaction.response.send_message(f"Got it — I'll remind you <t:{int(run_at.timestamp())}:R>.", ephemeral=True)

    @commands.Cog.listener()
    async def on_thread_create(self, thread: discord.Thread) -> None:
        if not isinstance(thread.parent, discord.ForumChannel):
            return
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, thread.guild.id, "forums"):
                return
            rule = await session.get(ForumRule, thread.parent.id)
        if rule and rule.auto_reply_checklist:
            await thread.send(
                f"{rule.auto_reply_checklist}\n\nClick **Mark Solved** once this is resolved:",
                view=ForumSolveView(rule.solved_tag_name, rule.lock_on_solve),
            )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return
        # Clear AFK when user talks & notify when AFK users are pinged
        key = (message.guild.id, message.author.id)
        if key in self._afk_users:
            del self._afk_users[key]
            await message.channel.send(f"Welcome back {message.author.mention}, cleared your AFK.", delete_after=5)
        for m in message.mentions:
            reason = self._afk_users.get((message.guild.id, m.id))
            if reason:
                await message.reply(f"{m.display_name} is AFK right now: *{reason}*", mention_author=False, delete_after=8)
                break

        # Auto-publish announcement channels
        if isinstance(message.channel, discord.TextChannel) and message.channel.is_news():
            async with self.bot.db.session() as session:
                if await is_module_enabled(session, message.guild.id, "autopublish"):
                    with contextlib.suppress(discord.HTTPException):
                        await message.publish()

        # Daily analytics + sticky + auto-slowmode
        now_m = time.monotonic()
        bucket = self._msg_spikes[message.channel.id]
        bucket.append(now_m)
        while bucket and (now_m - bucket[0]) > 10.0:
            bucket.popleft()

        day_iso = datetime.now(UTC).strftime("%Y-%m-%d")
        async with self.bot.db.session() as session:
            stat = await session.get(ServerAnalyticsDaily, (message.guild.id, day_iso))
            if stat is None:
                stat = ServerAnalyticsDaily(
                    guild_id=message.guild.id, day_iso=day_iso,
                    messages_count=0, joins_count=0, leaves_count=0, voice_minutes=0
                )
                session.add(stat)
            stat.messages_count = (stat.messages_count or 0) + 1

            sticky = await session.get(StickyMessage, message.channel.id)
            if sticky and isinstance(message.channel, discord.TextChannel):
                sticky.counter += 1
                if sticky.counter >= sticky.message_interval:
                    sticky.counter = 0
                    if sticky.last_message_id:
                        try:
                            old = await message.channel.fetch_message(sticky.last_message_id)
                            await old.delete()
                        except discord.HTTPException:
                            pass
                    posted = await message.channel.send(sticky.content)
                    sticky.last_message_id = posted.id

            frule = await session.get(ForumRule, message.channel.id)
            if (
                frule
                and frule.auto_slowmode_threshold > 0
                and len(bucket) >= frule.auto_slowmode_threshold
                and isinstance(message.channel, discord.TextChannel)
                and message.channel.slowmode_delay == 0
            ):
                await message.channel.edit(slowmode_delay=5, reason="Auto-slowmode spike guard")
                await message.channel.send("Chat's flying right now — turned on 5s slowmode briefly.")

    # --- Analytics & Backups ---
    @app_commands.command(name="stats", description="View server activity analytics for the last 7 days.")
    @app_commands.guild_only()
    async def stats_cmd(self, interaction: discord.Interaction, days: int = 7) -> None:
        assert interaction.guild is not None
        since = (datetime.now(UTC) - timedelta(days=max(1, min(90, days)))).strftime("%Y-%m-%d")
        async with self.bot.db.session() as session:
            stmt = select(
                func.coalesce(func.sum(ServerAnalyticsDaily.messages_count), 0),
                func.coalesce(func.sum(ServerAnalyticsDaily.joins_count), 0),
                func.coalesce(func.sum(ServerAnalyticsDaily.leaves_count), 0),
            ).where(ServerAnalyticsDaily.guild_id == interaction.guild.id, ServerAnalyticsDaily.day_iso >= since)
            msgs, joins, leaves = (await session.execute(stmt)).one()
        await interaction.response.send_message(
            f"**{interaction.guild.name} — Last {days} Days**\n"
            f"• Messages: `{msgs:,}` · Joins: `+{joins}` · Leaves: `-{leaves}` · Total Members: `{interaction.guild.member_count}`"
        )

    @app_commands.command(name="backup-create", description="Save a full JSON backup of channels, roles, and permissions.")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def backup_create_cmd(self, interaction: discord.Interaction, label: str = "Manual Backup") -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            snap = await save_snapshot(session, interaction.guild, snapshot_type="manual_backup", label=label)
        await interaction.response.send_message(f"Saved server backup snapshot `#{snap.id}` (`{label}`).", ephemeral=True)

    @tasks.loop(minutes=1)
    async def periodic_jobs_loop(self) -> None:
        now = datetime.now(UTC)
        async with self.bot.db.session() as session:
            # 1. End due giveaways
            due_gws = list(
                (await session.execute(select(Giveaway).where(Giveaway.ended.is_(False), Giveaway.ends_at <= now)))
                .scalars()
                .all()
            )
            for gw in due_gws:
                gw.ended = True
                guild = self.bot.get_guild(gw.guild_id)
                ch = guild.get_channel(gw.channel_id) if guild else None
                parts = json.loads(gw.participants_json or "[]")
                if isinstance(ch, discord.TextChannel):
                    if not parts:
                        await ch.send(f"Giveaway for **{gw.prize}** ended — nobody entered.")
                    else:
                        winners = random.sample(parts, k=min(gw.winner_count, len(parts)))
                        mentions = ", ".join(f"<@{uid}>" for uid in winners)
                        await ch.send(f"Congrats {mentions}! You won **{gw.prize}**!")

            # 2. Fire due reminders
            due_jobs = list(
                (
                    await session.execute(
                        select(ScheduledJob).where(
                            ScheduledJob.enabled.is_(True),
                            ScheduledJob.job_type == "reminder",
                            ScheduledJob.run_at <= now,
                        )
                    )
                )
                .scalars()
                .all()
            )
            for job in due_jobs:
                job.enabled = False
                data = json.loads(job.payload_json or "{}")
                ch = self.bot.get_channel(job.channel_id) if job.channel_id else None
                if isinstance(ch, discord.TextChannel):
                    await ch.send(f"<@{job.user_id}> Reminder: **{data.get('text', '')}**")

            # 3. Poll RSS / Social Feeds roughly every 10 mins (minute % 10 == 0)
            if now.minute % 10 == 0:
                feeds = list((await session.execute(select(SocialFeed).where(SocialFeed.enabled.is_(True)))).scalars().all())
                async with httpx.AsyncClient(timeout=10.0) as client:
                    for feed in feeds:
                        try:
                            resp = await client.get(feed.feed_url)
                            parsed = feedparser.parse(resp.text)
                            if parsed.entries:
                                latest = parsed.entries[0]
                                entry_id = str(getattr(latest, "id", getattr(latest, "link", "")))
                                if entry_id and entry_id != feed.last_entry_id:
                                    feed.last_entry_id = entry_id[:256]
                                    ch = self.bot.get_channel(feed.target_channel_id)
                                    if isinstance(ch, discord.TextChannel):
                                        title = getattr(latest, "title", "New Update")
                                        link = getattr(latest, "link", "")
                                        await ch.send(f"**{feed.platform.upper()} Update:** {title}\n{link}")
                        except Exception:
                            continue

    @periodic_jobs_loop.before_loop
    async def before_jobs(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot) -> None:
    await bot.add_cog(EngagementCog(bot))
