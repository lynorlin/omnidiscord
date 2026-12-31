"""Module #2: Permission-Gated AI Server Operator & Human-Like Conversational Chat Cog."""

from __future__ import annotations

import contextlib
import json
import re
import time
from collections import defaultdict, deque

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import select

from src.db.models import LevelConfig, LevelReward, OperatorAuditLog
from src.db.repository import (
    append_conversation_memory,
    get_daily_ai_totals,
    get_or_create_guild,
    get_or_create_style_profile,
    get_recent_conversation,
    is_module_enabled,
)
from src.operator import (
    OperatorPreviewView,
    build_guild_context_summary,
    export_tool_schemas_for_llm,
    revert_snapshot,
    validate_tool_calls,
)
from src.persona import (
    analyze_chat_messages,
    build_chat_system_prompt,
    build_operator_system_prompt,
    is_low_effort_stub,
    sanitize_human_reply,
)
from src.security import (
    AuthContext,
    check_off_topic_personal_work,
    is_operator_authorized,
    is_public_ai_authorized,
    neutralize_mass_pings,
)
from src.security.guards import wrap_untrusted_context

_ACTION_VERBS = re.compile(
    r"\b(?:create|make|add|move|transfer|put|rename|edit|change|update|delete|remove|lock|unlock|"
    r"set|fix|reorder|assign|give|take|timeout|mute|warn|kick|ban|unban|purge|clean|pin|unpin|undo|revert|setup|configure)\b",
    re.IGNORECASE,
)
_SERVER_TARGETS = re.compile(
    r"\b(?:channel|channels|category|categories|role|roles|permission|permissions|perms|overwrite|overwrites|"
    r"slowmode|topic|thread|level\s+system|level\s+roles?|leveling|xp\s+config|automod|workflow|welcome|ticket|modlog|audit)\b"
    r"|<#\d+>|<@&\d+>",
    re.IGNORECASE,
)
_MOD_VERBS_ON_USER = re.compile(
    r"\b(?:ban|unban|kick|timeout|mute|warn|purge|clear)\b.{0,30}<@!?\d+>",
    re.IGNORECASE,
)


def looks_like_operator_command(text: str) -> bool:
    """Detect whether a direct message is asking the bot to execute a server admin action."""
    return bool((_ACTION_VERBS.search(text) and _SERVER_TARGETS.search(text)) or _MOD_VERBS_ON_USER.search(text))


def _make_auth_ctx(interaction: discord.Interaction | discord.Message) -> AuthContext:
    if isinstance(interaction, discord.Interaction):
        user = interaction.user
        guild = interaction.guild
        ch = interaction.channel
    else:
        user = interaction.author
        guild = interaction.guild
        ch = interaction.channel

    role_ids = {r.id for r in user.roles} if isinstance(user, discord.Member) else set()
    perms = user.guild_permissions if isinstance(user, discord.Member) else discord.Permissions.none()
    return AuthContext(
        user_id=user.id,
        guild_id=guild.id if guild else None,
        guild_owner_id=guild.owner_id if guild else None,
        role_ids=role_ids,
        channel_id=ch.id if ch else None,
        is_dm=guild is None,
        has_manage_guild=perms.manage_guild,
        has_administrator=perms.administrator,
    )


class OperatorCog(commands.Cog):
    """Natural-language server operator (/do, /undo) and human-like chat persona."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self._style_buffers: dict[int, deque[str]] = defaultdict(lambda: deque(maxlen=80))
        self._ambient_buffers: dict[int, deque[str]] = defaultdict(lambda: deque(maxlen=8))
        self._style_msg_counts: dict[int, int] = defaultdict(int)
        self._limit_notified_at: dict[tuple[int, int], float] = {}

    async def _plan_operator_view(
        self,
        session,
        guild: discord.Guild,
        actor: discord.Member,
        instruction: str,
    ) -> tuple[str | None, OperatorPreviewView | None]:
        """Plan tool calls, validate bot + actor hierarchy, and build a preview card."""
        lvl_cfg = await session.get(LevelConfig, guild.id)
        rewards = list(
            (await session.execute(select(LevelReward).where(LevelReward.guild_id == guild.id))).scalars().all()
        )
        bot_member = guild.me
        if bot_member is None:
            return "Bot member is not ready yet.", None

        context_txt = build_guild_context_summary(guild, bot_member, lvl_cfg, rewards)
        sys_prompt = build_operator_system_prompt(guild.name)
        user_prompt = f"Server Context:\n{context_txt}\n\nAdmin Request:\n{instruction}"

        ai_resp = await self.bot.ai_provider.plan_tools(
            sys_prompt,
            user_prompt,
            export_tool_schemas_for_llm(instruction=instruction),
        )
        await self.bot.budget_limiter.record_usage(
            session,
            guild.id,
            actor.id,
            ai_resp.provider,
            ai_resp.model,
            ai_resp.input_tokens,
            ai_resp.output_tokens,
        )

        if not ai_resp.tool_calls:
            reply = self.bot.scrubber.scrub(sanitize_human_reply(ai_resp.text))
            return reply, None

        report = validate_tool_calls(guild, bot_member, ai_resp.tool_calls, actor=actor)
        if not report.valid:
            errs = "\n".join(f"• {e}" for e in report.errors)
            return f"Hit a snag before running that:\n{errs}", None

        audit = OperatorAuditLog(
            guild_id=guild.id,
            actor_user_id=actor.id,
            prompt_text=instruction,
            planned_tools_json=json.dumps(
                [{"name": s.tool_name, "args": s.args.model_dump()} for s in report.steps]
            ),
            status="previewed",
        )
        session.add(audit)
        await session.flush()

        summary = self.bot.scrubber.scrub(sanitize_human_reply(ai_resp.text))
        view = OperatorPreviewView(
            bot=self.bot,
            requester_id=actor.id,
            guild_id=guild.id,
            prompt_text=instruction,
            summary=summary,
            report=report,
            audit_log_id=audit.id,
        )
        return None, view

    @app_commands.command(name="do", description="Tell the bot what to build, fix, or configure in your server.")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(instruction="Plain-English instruction (e.g. 'create a VIP category and fix level roles')")
    async def do_cmd(self, interaction: discord.Interaction, instruction: str) -> None:
        assert interaction.guild is not None
        assert isinstance(interaction.user, discord.Member)
        auth = _make_auth_ctx(interaction)

        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, interaction.guild.id, "ai_operator"):
                await interaction.response.send_message("The AI Operator module is turned off in `/features`.", ephemeral=True)
                return
            gcfg = await get_or_create_guild(session, interaction.guild.id)
            ok, reason = is_operator_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await interaction.response.send_message(reason, ephemeral=True)
                return

            budget = await self.bot.budget_limiter.check_and_prepare(
                session, interaction.guild.id, interaction.user.id, is_privileged=True, prompt_text=instruction
            )
            if not budget.allowed:
                await interaction.response.send_message(budget.reason, ephemeral=True)
                return

            await interaction.response.defer(thinking=True)
            err_or_text, view = await self._plan_operator_view(session, interaction.guild, interaction.user, instruction)

        if view is not None:
            await interaction.followup.send(view=view)
        else:
            await interaction.followup.send(err_or_text or "No actionable steps were generated.")

    @app_commands.command(name="undo", description="Revert the last AI Operator change using its saved snapshot.")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def undo_cmd(self, interaction: discord.Interaction, snapshot_id: int | None = None) -> None:
        assert interaction.guild is not None
        auth = _make_auth_ctx(interaction)
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(session, interaction.guild.id)
            ok, reason = is_operator_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await interaction.response.send_message(reason, ephemeral=True)
                return
            await interaction.response.defer(thinking=True)
            reverted_ok, msg = await revert_snapshot(session, interaction.guild, snapshot_id)
        await interaction.followup.send(msg if reverted_ok else f"Couldn't undo: {msg}")

    persona_group = app_commands.Group(
        name="persona",
        description="Control how human-like the bot sounds and sync its slang to this server.",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )

    @persona_group.command(name="tone", description="Set the bot's conversational personality preset.")
    @app_commands.choices(
        preset=[
            app_commands.Choice(name="Natural Co-Admin (Default)", value="natural"),
            app_commands.Choice(name="Chill Community Regular", value="chill"),
            app_commands.Choice(name="Mirror Server Chat Style", value="mirror"),
            app_commands.Choice(name="Professional & Direct", value="professional"),
            app_commands.Choice(name="Custom Vibe", value="custom"),
        ]
    )
    async def persona_tone(
        self,
        interaction: discord.Interaction,
        preset: str,
        custom_note: str | None = None,
    ) -> None:
        assert interaction.guild is not None
        auth = _make_auth_ctx(interaction)
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(session, interaction.guild.id)
            ok, reason = is_operator_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await interaction.response.send_message(reason, ephemeral=True)
                return
            gcfg.persona_preset = preset
            if custom_note is not None:
                gcfg.custom_persona_prompt = custom_note[:300]
        await interaction.response.send_message(f"Persona updated to **{preset}**.", ephemeral=True)

    @persona_group.command(name="language", description="Set how casual/edgy the bot's slang can get.")
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="Clean (No swearing)", value="clean"),
            app_commands.Choice(name="Casual Slang (Light conversational swearing)", value="casual_slang"),
            app_commands.Choice(name="Unfiltered Vibe (Matches server slang; slurs/abuse still blocked)", value="unfiltered_vibe"),
        ]
    )
    async def persona_language(self, interaction: discord.Interaction, mode: str) -> None:
        assert interaction.guild is not None
        auth = _make_auth_ctx(interaction)
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(session, interaction.guild.id)
            ok, reason = is_operator_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await interaction.response.send_message(reason, ephemeral=True)
                return
            gcfg.profanity_mode = mode
            prof = await get_or_create_style_profile(session, interaction.guild.id)
            prof.profanity_mode = mode
        await interaction.response.send_message(f"Language mode set to `{mode}`.", ephemeral=True)

    @persona_group.command(name="sync-style", description="Analyze recent public chat here so the bot matches server slang & cadence.")
    async def persona_sync_style(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message("Run this in a normal text channel.", ephemeral=True)
            return
        auth = _make_auth_ctx(interaction)
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(session, interaction.guild.id)
            ok, reason = is_operator_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await interaction.response.send_message(reason, ephemeral=True)
                return

        await interaction.response.defer(ephemeral=True, thinking=True)
        msgs = [m.content async for m in interaction.channel.history(limit=120) if not m.author.bot and m.content]
        snap = analyze_chat_messages(msgs)
        async with self.bot.db.session() as session:
            prof = await get_or_create_style_profile(session, interaction.guild.id)
            prof.casing_style = snap.casing_style
            prof.punctuation_style = snap.punctuation_style
            prof.avg_words = snap.avg_words
            prof.top_slang_json = json.dumps(snap.top_slang)
            prof.top_emotes_json = json.dumps(snap.top_emotes)
            prof.sample_count = snap.sample_count
        await interaction.followup.send(
            f"Synced style from `{snap.sample_count}` messages: `{snap.to_summary_line()}`",
            ephemeral=True,
        )

    @persona_group.command(name="reset-style", description="Clear learned server slang profile.")
    async def persona_reset_style(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        auth = _make_auth_ctx(interaction)
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(session, interaction.guild.id)
            ok, reason = is_operator_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await interaction.response.send_message(reason, ephemeral=True)
                return
            prof = await get_or_create_style_profile(session, interaction.guild.id)
            prof.casing_style = "mixed"
            prof.punctuation_style = "light"
            prof.top_slang_json = "[]"
            prof.top_emotes_json = "[]"
            prof.sample_count = 0
        await interaction.response.send_message("Cleared learned style profile.", ephemeral=True)

    @app_commands.command(name="ai-access", description="Control who is allowed to chat with the bot (server-wide, channel-only, or admin-only).")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="Everyone in Server (Rate-Limited Safe Chat)", value="all_members"),
            app_commands.Choice(name="Only Specific Channel(s)", value="channel_scoped"),
            app_commands.Choice(name="Trusted Roles Only", value="trusted_roles"),
            app_commands.Choice(name="Admins / Owners Only", value="owner_only"),
        ]
    )
    async def ai_access_cmd(
        self,
        interaction: discord.Interaction,
        mode: str,
        channel: discord.TextChannel | None = None,
    ) -> None:
        assert interaction.guild is not None
        auth = _make_auth_ctx(interaction)
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(session, interaction.guild.id)
            ok, reason = is_operator_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await interaction.response.send_message(reason, ephemeral=True)
                return
            gcfg.ai_access_mode = mode
            if channel is not None:
                try:
                    existing = [int(x) for x in json.loads(gcfg.ai_allowed_channel_ids_json or "[]")]
                except (ValueError, TypeError):
                    existing = []
                if channel.id not in existing:
                    existing.append(channel.id)
                gcfg.ai_allowed_channel_ids_json = json.dumps(existing)
        extra = f" (added <#{channel.id}>)" if channel else ""
        await interaction.response.send_message(
            f"AI chat access updated to `{mode}`{extra}. Admin `/do` and dangerous commands remain locked to Admins/Owners.",
            ephemeral=True,
        )

    @app_commands.command(name="ai-budget", description="Check today's AI token & cost usage and safety access mode.")
    @app_commands.guild_only()
    async def ai_budget_cmd(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(session, interaction.guild.id)
            tokens, usd = await get_daily_ai_totals(session)
        await interaction.response.send_message(
            f"**AI Safety & Budget Status**\n"
            f"• Access Mode: `{gcfg.ai_access_mode}` · Provider: `{self.bot.settings.ai_provider}` (`{self.bot.settings.ai_model}`)\n"
            f"• Last 24h Usage: `{tokens:,}` / `{self.bot.settings.ai_daily_token_cap:,}` tokens · "
            f"`${usd:.4f}` / `${self.bot.settings.ai_daily_budget_usd:.2f}`",
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or self.bot.user is None:
            return
        if message.guild is not None and message.content and not message.content.startswith(("/", "!")):
            gid = message.guild.id
            clean_ambient = re.sub(r"<@!?\d+>", "", message.content).strip()
            if clean_ambient and len(clean_ambient.split()) >= 2:
                self._style_buffers[gid].append(clean_ambient[:200])
                self._style_msg_counts[gid] += 1
            if clean_ambient and self.bot.user not in message.mentions:
                self._ambient_buffers[message.channel.id].append(
                    wrap_untrusted_context(message.author.display_name, clean_ambient[:140])
                )
            if self._style_msg_counts[gid] >= 15:
                self._style_msg_counts[gid] = 0
                snap = analyze_chat_messages(list(self._style_buffers[gid]))
                if snap.sample_count > 0:
                    async with self.bot.db.session() as session:
                        prof = await get_or_create_style_profile(session, gid)
                        prof.casing_style = snap.casing_style
                        prof.punctuation_style = snap.punctuation_style
                        prof.avg_words = snap.avg_words
                        prof.top_slang_json = json.dumps(snap.top_slang)
                        prof.top_emotes_json = json.dumps(snap.top_emotes)
                        prof.sample_count = snap.sample_count

        if self.bot.user not in message.mentions and message.guild is not None:
            return

        cleaned = re.sub(rf"<@!?{self.bot.user.id}>", "", message.content).strip()
        if not cleaned:
            cleaned = "hey"

        auth = _make_auth_ctx(message)
        if message.guild is None:
            ok, reason = is_public_ai_authorized(auth, self.bot.settings, None)
            if not ok:
                await message.reply(reason, mention_author=False)
                return
            return

        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, message.guild.id, "ai_operator"):
                return
            gcfg = await get_or_create_guild(
                session,
                message.guild.id,
                default_persona_preset=self.bot.settings.default_persona_preset,
                default_profanity_mode=self.bot.settings.default_profanity_mode,
                default_ai_access_mode=self.bot.settings.ai_access_mode,
            )
            ok, reason = is_public_ai_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await message.reply(reason, mention_author=False)
                return

            is_priv, _ = is_operator_authorized(auth, self.bot.settings, gcfg)
            if looks_like_operator_command(cleaned):
                if not is_priv:
                    await message.reply(
                        "Only admins with Administrator power or the server owner can change server channels, roles, or settings.",
                        mention_author=False,
                    )
                    return
                if isinstance(message.author, discord.Member):
                    budget = await self.bot.budget_limiter.check_and_prepare(
                        session, message.guild.id, message.author.id, is_privileged=True, prompt_text=cleaned
                    )
                    if not budget.allowed:
                        await message.reply(budget.reason, mention_author=False)
                        return
                    async with message.channel.typing():
                        err_or_text, view = await self._plan_operator_view(
                            session, message.guild, message.author, cleaned
                        )
                    if view is not None:
                        await message.reply(view=view, mention_author=False)
                    else:
                        await message.reply((err_or_text or "No actionable steps were generated.")[:1900], mention_author=False)
                    return

            blocked_personal, refusal = check_off_topic_personal_work(cleaned, is_priv)
            if blocked_personal:
                await self.bot.budget_limiter.record_usage(
                    session, message.guild.id, message.author.id, self.bot.settings.ai_provider,
                    self.bot.settings.ai_model, 0, 0, blocked_reason="off_topic_personal_work"
                )
                await message.reply(refusal, mention_author=False)
                return

            budget = await self.bot.budget_limiter.check_and_prepare(
                session, message.guild.id, message.author.id, is_privileged=is_priv, prompt_text=cleaned
            )
            if not budget.allowed:
                await self.bot.budget_limiter.record_usage(
                    session, message.guild.id, message.author.id, self.bot.settings.ai_provider,
                    self.bot.settings.ai_model, 0, 0, blocked_reason="rate_or_budget"
                )
                now_ts = time.monotonic()
                warn_key = (message.guild.id, message.author.id)
                if now_ts - self._limit_notified_at.get(warn_key, 0.0) < 90.0:
                    with contextlib.suppress(discord.HTTPException):
                        await message.add_reaction("⏳")
                else:
                    self._limit_notified_at[warn_key] = now_ts
                    await message.reply(budget.reason, mention_author=False)
                return

            style = await get_or_create_style_profile(session, message.guild.id)

            # Cold-start auto-bootstrap: analyze recent real human chat in this channel if DB restarted empty
            if style.sample_count == 0 or not self._ambient_buffers[message.channel.id]:
                try:
                    raw_hist = [
                        m async for m in message.channel.history(limit=60)
                        if m.id != message.id and not m.author.bot and m.content and not m.content.startswith(("/", "!"))
                    ]
                    if raw_hist:
                        ambient_seed = [
                            wrap_untrusted_context(m.author.display_name, m.content[:140])
                            for m in reversed(raw_hist[:6])
                            if self.bot.user not in m.mentions
                        ]
                        if ambient_seed and not self._ambient_buffers[message.channel.id]:
                            self._ambient_buffers[message.channel.id].extend(ambient_seed)
                        if style.sample_count == 0:
                            texts = [re.sub(r"<@!?\d+>", "", m.content).strip() for m in raw_hist if m.content]
                            snap = analyze_chat_messages([t for t in texts if len(t.split()) >= 2] or texts)
                            if snap.sample_count > 0:
                                style.casing_style = snap.casing_style
                                style.punctuation_style = snap.punctuation_style
                                style.avg_words = snap.avg_words
                                style.top_slang_json = json.dumps(snap.top_slang)
                                style.top_emotes_json = json.dumps(snap.top_emotes)
                                style.sample_count = snap.sample_count
                except discord.HTTPException:
                    pass

            ambient_lines = list(self._ambient_buffers[message.channel.id])[-5:]
            ambient_context = "\n".join(ambient_lines)

            history = await get_recent_conversation(session, message.guild.id, message.channel.id, limit=8)
            messages_payload: list[dict[str, str]] = []
            for h in history:
                if h.role == "assistant" and is_low_effort_stub(h.content):
                    continue
                if h.role == "user":
                    messages_payload.append({"role": "user", "content": wrap_untrusted_context(h.author_name, h.content)})
                else:
                    messages_payload.append({"role": "assistant", "content": h.content})
            messages_payload.append({"role": "user", "content": wrap_untrusted_context(message.author.display_name, cleaned)})

            sys_prompt = build_chat_system_prompt(
                message.guild.name,
                gcfg,
                style,
                is_priv,
                ambient_context=ambient_context,
            )

            async with message.channel.typing():
                ai_resp = await self.bot.ai_provider.chat(
                    sys_prompt,
                    messages_payload,
                    max(budget.max_output_tokens, 350),
                )
                in_tok, out_tok = ai_resp.input_tokens, ai_resp.output_tokens
                reply = sanitize_human_reply(ai_resp.text, casing_style=style.casing_style)

                # Quality retry: never send a broken 1-word / 2-word fragment back to Discord
                if is_low_effort_stub(reply, cleaned):
                    retry_sys = (
                        f"{sys_prompt}\n\n"
                        "CRITICAL FIX: Your previous draft was way too short or a broken single-word stub. "
                        "Write a full, witty, natural 1-2 sentence reply (minimum 8 words) talking like a real person."
                    )
                    retry_resp = await self.bot.ai_provider.chat(
                        retry_sys,
                        messages_payload,
                        max(budget.max_output_tokens, 400),
                    )
                    in_tok += retry_resp.input_tokens
                    out_tok += retry_resp.output_tokens
                    ai_resp = retry_resp
                    retry_reply = sanitize_human_reply(retry_resp.text, casing_style=style.casing_style)
                    if not is_low_effort_stub(retry_reply, cleaned):
                        reply = retry_reply

            await self.bot.budget_limiter.record_usage(
                session,
                message.guild.id,
                message.author.id,
                ai_resp.provider,
                ai_resp.model,
                in_tok,
                out_tok,
            )

            reply = neutralize_mass_pings(reply, allow_role_pings=False)
            reply = self.bot.scrubber.scrub(reply)

            await append_conversation_memory(
                session, message.guild.id, message.channel.id, message.author.id,
                message.author.display_name, "user", cleaned
            )
            await append_conversation_memory(
                session, message.guild.id, message.channel.id, self.bot.user.id,
                "koshur boi", "assistant", reply
            )

        await message.reply(reply[:1900], mention_author=False)


async def setup(bot) -> None:
    await bot.add_cog(OperatorCog(bot))
