"""Module #2: Permission-Gated AI Server Operator & Human-Like Conversational Chat Cog."""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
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
    TurnVibe,
    analyze_chat_messages,
    analyze_turn_vibe,
    build_chat_system_prompt,
    build_operator_system_prompt,
    is_low_effort_stub,
    sanitize_human_reply,
    split_human_bubbles,
)
from src.persona.style_profiler import decode_slang_list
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
        self._ambient_buffers: dict[int, deque[str]] = defaultdict(lambda: deque(maxlen=10))
        self._member_vibes: dict[tuple[int, int], deque[str]] = defaultdict(lambda: deque(maxlen=6))
        self._style_msg_counts: dict[int, int] = defaultdict(int)
        self._limit_notified_at: dict[tuple[int, int], float] = {}
        self._last_ambient_react_at: dict[int, float] = {}
        self._reactions_enabled: dict[int, bool] = {}
        self._last_bot_spoke_at: dict[int, float] = {}
        self._last_convo_partner: dict[int, tuple[int, float]] = {}
        self._unanswered_lurks: dict[int, int] = defaultdict(int)
        self._lurk_enabled: dict[int, bool] = {}

    async def _describe_message_context(self, message: discord.Message, cleaned: str) -> str:
        """Enrich message text with replied-to snippets, GIFs, images, or stickers."""
        parts: list[str] = []
        if message.reference and message.reference.message_id:
            ref_msg = message.reference.resolved
            if not isinstance(ref_msg, discord.Message):
                with contextlib.suppress(discord.HTTPException):
                    ref_msg = await message.channel.fetch_message(message.reference.message_id)
            if isinstance(ref_msg, discord.Message):
                ref_snippet = (ref_msg.content or "").strip()[:100]
                if not ref_snippet and ref_msg.attachments:
                    ref_snippet = "[sent an attachment/gif]"
                elif not ref_snippet and ref_msg.stickers:
                    ref_snippet = f"[sticker: {ref_msg.stickers[0].name}]"
                if ref_snippet:
                    parts.append(f"[replying to {ref_msg.author.display_name}: {ref_snippet}]")

        body = cleaned.strip()
        if any(ext in body.lower() for ext in (".gif", "tenor.com", "giphy.com")):
            parts.append("[sent a gif]")
        for att in message.attachments[:2]:
            fname = att.filename.lower()
            if fname.endswith(".gif"):
                parts.append("[sent a gif]")
            elif fname.endswith((".png", ".jpg", ".jpeg", ".webp")):
                parts.append("[sent an image]")
        for st in message.stickers[:1]:
            parts.append(f"[sent sticker: {st.name}]")

        if body:
            parts.append(body)
        return " ".join(parts).strip() or "hey"

    def _should_lurk_reply(self, message: discord.Message, cleaned: str) -> bool:
        """Decide when koshur boi should jump into group chat organically without an explicit @ping."""
        if message.guild is None or not self._lurk_enabled.get(message.guild.id, True):
            return False
        if not isinstance(message.channel, discord.TextChannel):
            return False
        ch_low = message.channel.name.lower()
        if any(k in ch_low for k in ("rule", "guide", "ticket", "mod", "log", "role", "verify", "announce")):
            return False

        now = time.monotonic()
        ch_id = message.channel.id
        partner_id, partner_ts = self._last_convo_partner.get(ch_id, (0, 0.0))
        if partner_id == message.author.id and (now - partner_ts) <= 32.0 and cleaned:
            return True

        if self._unanswered_lurks[ch_id] >= 1:
            return False
        if (now - self._last_bot_spoke_at.get(ch_id, 0.0)) < 65.0:
            return False

        low = cleaned.lower()
        hooks = (
            "bored", "boredd", "dead chat", "dead server", "anyone up", "anyone here",
            "wassup", "rage bait", "ragebait", "ain't gonna work", "this bot", "koshur",
            "what u think", "wtf", "bruh", "sybau",
        )
        if any(h in low for h in hooks):
            return True
        if (message.attachments or ".gif" in low) and len(self._ambient_buffers[ch_id]) >= 2:
            return random.random() < 0.35
        return False

    def _pick_guild_emotes(self, guild: discord.Guild, limit: int = 8) -> list[str]:
        """Return a varied sample of live custom server emojis so the bot doesn't spam one emote."""
        anim = [str(e) for e in guild.emojis if e.animated]
        static = [str(e) for e in guild.emojis if not e.animated]
        random.shuffle(anim)
        random.shuffle(static)
        return (anim + static)[:limit]

    async def _maybe_ambient_react(self, message: discord.Message, vibe: TurnVibe) -> None:
        """Occasionally drop a fitting custom server reaction emoji on lively chat messages."""
        if message.guild is None or not self._reactions_enabled.get(message.guild.id, True):
            return
        now_ts = time.monotonic()
        if now_ts - self._last_ambient_react_at.get(message.channel.id, 0.0) < 50.0:
            return
        low = message.content.lower()
        preferred_names: list[str] = []
        if any(k in low for k in ("chai", "kahwa", "tea", "morning", "coffee")):
            preferred_names = ["peepo_coffee", "bro_cooked", "frieren_comfy"]
        elif any(k in low for k in ("cinema", "peak", "goat", "w ", "legend")):
            preferred_names = ["abs_cinema", "cinema_pakol", "gigachad", "nodders"]
        elif vibe.mode == "roast_edgy":
            preferred_names = ["luffy_damn", "cat_rage", "sukuna_smirk", "chika_bonk", "skull_nah"]
        elif vibe.mode == "hype_slang":
            preferred_names = ["anya_waku", "catJAM", "peepo_cheer", "letsgo", "gojo_insane"]
        elif vibe.mode == "warm_nice":
            preferred_names = ["frieren_pat", "nodders", "anya_waku"]

        if not preferred_names or random.random() > 0.35:
            return
        by_name = {e.name: e for e in message.guild.emojis}
        chosen = next((by_name[n] for n in preferred_names if n in by_name), None)
        if chosen is not None:
            with contextlib.suppress(discord.HTTPException):
                await message.add_reaction(chosen)
                self._last_ambient_react_at[message.channel.id] = now_ts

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
            app_commands.Choice(name="Chaotic Demon (Unhinged & Savage)", value="chaos_demon"),
            app_commands.Choice(name="Natural Co-Admin", value="natural"),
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

    @persona_group.command(name="learn", description="Teach the bot custom slang, phrases, or inside jokes to use naturally.")
    @app_commands.describe(slang="Comma-separated slang words or short phrases (e.g. 'walai, trath, cooked bro')")
    async def persona_learn(self, interaction: discord.Interaction, slang: str) -> None:
        assert interaction.guild is not None
        auth = _make_auth_ctx(interaction)
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(session, interaction.guild.id)
            ok, reason = is_operator_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await interaction.response.send_message(reason, ephemeral=True)
                return
            words = [w.strip()[:32] for w in slang.split(",") if w.strip()]
            if not words:
                await interaction.response.send_message("Pass at least one slang word or phrase.", ephemeral=True)
                return
            prof = await get_or_create_style_profile(session, interaction.guild.id)
            existing = decode_slang_list(prof.top_slang_json)
            merged = list(dict.fromkeys([*words, *existing]))[:24]
            prof.top_slang_json = json.dumps(merged)
            prof.sample_count = max(prof.sample_count, len(merged))
        await interaction.response.send_message(f"Learned server lingo: `{', '.join(words)}`", ephemeral=True)

    @persona_group.command(name="reactions", description="Toggle whether the bot drops organic custom emoji reactions in live chat.")
    async def persona_reactions(self, interaction: discord.Interaction, enabled: bool) -> None:
        assert interaction.guild is not None
        auth = _make_auth_ctx(interaction)
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(session, interaction.guild.id)
            ok, reason = is_operator_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await interaction.response.send_message(reason, ephemeral=True)
                return
        self._reactions_enabled[interaction.guild.id] = enabled
        await interaction.response.send_message(
            f"Organic server emoji reactions turned **{'ON' if enabled else 'OFF'}**.", ephemeral=True
        )

    @persona_group.command(name="lurk", description="Toggle whether koshur boi organically jumps into dead or spicy chat without a ping.")
    async def persona_lurk(self, interaction: discord.Interaction, enabled: bool) -> None:
        assert interaction.guild is not None
        auth = _make_auth_ctx(interaction)
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(session, interaction.guild.id)
            ok, reason = is_operator_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await interaction.response.send_message(reason, ephemeral=True)
                return
        self._lurk_enabled[interaction.guild.id] = enabled
        await interaction.response.send_message(
            f"Organic chat jump-ins turned **{'ON' if enabled else 'OFF'}**.", ephemeral=True
        )

    async def _run_member_banter_cmd(
        self,
        interaction: discord.Interaction,
        mode: str,
        target: discord.Member | None,
        spice: str = "medium",
    ) -> None:
        assert interaction.guild is not None
        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message("Run this in a text channel.", ephemeral=True)
            return
        subject = target or (interaction.user if isinstance(interaction.user, discord.Member) else None)
        if subject is None:
            return
        auth = _make_auth_ctx(interaction)
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(
                session,
                interaction.guild.id,
                default_persona_preset=self.bot.settings.default_persona_preset,
                default_profanity_mode=self.bot.settings.default_profanity_mode,
                default_ai_access_mode=self.bot.settings.ai_access_mode,
            )
            ok, reason = is_public_ai_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await interaction.response.send_message(reason, ephemeral=True)
                return
            is_priv, _ = is_operator_authorized(auth, self.bot.settings, gcfg)
            budget = await self.bot.budget_limiter.check_and_prepare(
                session, interaction.guild.id, interaction.user.id, is_privileged=is_priv, prompt_text=mode
            )
            if not budget.allowed:
                await interaction.response.send_message(budget.reason, ephemeral=True)
                return

        await interaction.response.defer(thinking=True)
        msgs = [
            m.content
            async for m in interaction.channel.history(limit=80)
            if m.author.id == subject.id and m.content and not m.content.startswith(("/", "!"))
        ][:10]
        if not msgs:
            msgs = [
                f"{m.author.display_name}: {m.content}"
                async for m in interaction.channel.history(limit=25)
                if not m.author.bot and m.content
            ][:8]
        sample_block = "\n".join(f"- {m[:160]}" for m in msgs) or "- (silent lurker with zero recent messages)"
        emotes = " ".join(self._pick_guild_emotes(interaction.guild, 6))

        if mode == "roast":
            direction = (
                f"Write a hilarious, punchy 2-sentence Discord roast of {subject.display_name} ({spice} spice, server slang "
                f"allowed; casual bad words OK if profanity mode allows, NEVER use racial slurs or mean real-life harm). "
                "Call out something specific from their recent messages if available. Don't act like an AI."
            )
        else:
            direction = (
                f"Write a warm, hype, charismatic 2-sentence shoutout/compliment for {subject.display_name} using genuine good words, "
                "homie respect, and casual slang. Reference what they've been talking about if available. Zero corny robot filler."
            )

        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(
                session,
                interaction.guild.id,
                default_persona_preset=self.bot.settings.default_persona_preset,
                default_profanity_mode=self.bot.settings.default_profanity_mode,
                default_ai_access_mode=self.bot.settings.ai_access_mode,
            )
            style = await get_or_create_style_profile(session, interaction.guild.id)
            sys_prompt = build_chat_system_prompt(
                interaction.guild.name,
                gcfg,
                style,
                is_priv,
                live_emotes=self._pick_guild_emotes(interaction.guild, 6),
            )
            ai_resp = await self.bot.ai_provider.chat(
                sys_prompt,
                [{"role": "user", "content": f"{direction}\n\nRecent messages:\n{sample_block}\nEmotes: {emotes}"}],
                360,
            )
            await self.bot.budget_limiter.record_usage(
                session, interaction.guild.id, interaction.user.id, ai_resp.provider, ai_resp.model,
                ai_resp.input_tokens, ai_resp.output_tokens,
            )
        reply = sanitize_human_reply(ai_resp.text, casing_style=style.casing_style, force_natural_case=(mode == "hype"))
        reply = self.bot.scrubber.scrub(neutralize_mass_pings(reply, allow_role_pings=False))
        prefix = f"{subject.mention} " if target else ""
        await interaction.followup.send(f"{prefix}{reply}"[:1950])

    @app_commands.command(name="roast", description="Drop a funny chat-aware roast on someone based on their recent messages.")
    @app_commands.guild_only()
    @app_commands.choices(
        spice=[
            app_commands.Choice(name="Playful", value="playful"),
            app_commands.Choice(name="Spicy", value="spicy"),
            app_commands.Choice(name="Ruthless", value="ruthless"),
        ]
    )
    async def roast_cmd(
        self,
        interaction: discord.Interaction,
        member: discord.Member | None = None,
        spice: str = "spicy",
    ) -> None:
        await self._run_member_banter_cmd(interaction, "roast", member, spice=spice)

    @app_commands.command(name="hype", description="Give someone a warm, genuine W-homie hype boost using good vibes & slang.")
    @app_commands.guild_only()
    async def hype_cmd(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        await self._run_member_banter_cmd(interaction, "hype", member)

    @app_commands.command(name="tldr", description="Summarize the last messages in this channel in 3-5 punchy human bullets.")
    @app_commands.guild_only()
    async def tldr_cmd(self, interaction: discord.Interaction, messages: int = 40) -> None:
        assert interaction.guild is not None
        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message("Run this inside a text channel.", ephemeral=True)
            return
        auth = _make_auth_ctx(interaction)
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(
                session,
                interaction.guild.id,
                default_persona_preset=self.bot.settings.default_persona_preset,
                default_profanity_mode=self.bot.settings.default_profanity_mode,
                default_ai_access_mode=self.bot.settings.ai_access_mode,
            )
            ok, reason = is_public_ai_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                await interaction.response.send_message(reason, ephemeral=True)
                return
            is_priv, _ = is_operator_authorized(auth, self.bot.settings, gcfg)
            budget = await self.bot.budget_limiter.check_and_prepare(
                session, interaction.guild.id, interaction.user.id, is_privileged=is_priv, prompt_text="tldr"
            )
            if not budget.allowed:
                await interaction.response.send_message(budget.reason, ephemeral=True)
                return

        await interaction.response.defer(thinking=True)
        count = max(15, min(80, messages))
        raw = [
            f"{m.author.display_name}: {m.content[:140]}"
            async for m in interaction.channel.history(limit=count)
            if not m.author.bot and m.content and not m.content.startswith(("/", "!"))
        ]
        raw.reverse()
        if not raw:
            await interaction.followup.send("Dead quiet in here—nothing recent to summarize yet.", ephemeral=True)
            return
        transcript = "\n".join(raw[-50:])
        async with self.bot.db.session() as session:
            ai_resp = await self.bot.ai_provider.chat(
                (
                    f"Summarize this Discord channel chat from '{interaction.guild.name}' in 3 to 5 crisp human bullet points. "
                    "Capture who was talking, any funny roast/drama, and key takeaways. Zero corporate fluff."
                ),
                [{"role": "user", "content": transcript[:3500]}],
                420,
            )
            await self.bot.budget_limiter.record_usage(
                session, interaction.guild.id, interaction.user.id, ai_resp.provider, ai_resp.model,
                ai_resp.input_tokens, ai_resp.output_tokens,
            )
        summary = self.bot.scrubber.scrub(neutralize_mass_pings(ai_resp.text, allow_role_pings=False))
        await interaction.followup.send(f"**TL;DR — #{interaction.channel.name}** *(last {len(raw)} msgs)*\n{summary[:1800]}")

    @app_commands.command(name="vibe", description="See the live chat vibe, slang, good words, bad words, and mood read right now.")
    @app_commands.guild_only()
    async def vibe_cmd(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        assert interaction.guild is not None
        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message("Run this in a text channel.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        raw = [
            m
            async for m in interaction.channel.history(limit=80)
            if not m.author.bot and m.content and not m.content.startswith(("/", "!"))
            and (member is None or m.author.id == member.id)
        ]
        texts = [m.content for m in raw]
        snap = analyze_chat_messages(texts)
        turn = analyze_turn_vibe(texts[0] if texts else "hey", texts[1:5], texts[:6])
        label = member.display_name if member else f"#{interaction.channel.name}"
        embed = discord.Embed(
            title=f"🎧 Live Vibe Read — {label}",
            description=(
                f"**Sampled Messages:** `{snap.sample_count}`\n"
                f"**Room Energy:** `{snap.channel_energy}` · **Detected Tone:** `{turn.mode}`\n"
                f"**Casing / Punctuation:** `{snap.casing_style}` / `{snap.punctuation_style}`\n\n"
                f"**Top Slang & Lingo:** `{', '.join(snap.top_slang[:12]) or 'none yet'}`\n"
                f"**Good / Friendly Words:** `{', '.join(snap.good_words[:8]) or 'none yet'}`\n"
                f"**Bad / Roast Words:** `{', '.join(snap.bad_words[:8]) or 'none yet'}`\n"
                f"**Top Emotes Seen:** {' '.join(snap.top_emotes[:6]) or '*none*'}"
            ),
            colour=discord.Colour.from_rgb(88, 101, 242),
        )
        await interaction.followup.send(embed=embed)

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
        if message.guild is not None and (message.content or message.attachments or message.stickers) and not message.content.startswith(("/", "!")):
            gid = message.guild.id
            clean_ambient = re.sub(r"<@!?\d+>", "", message.content or "").strip()
            if clean_ambient and len(clean_ambient.split()) >= 2:
                self._style_buffers[gid].append(clean_ambient[:200])
                self._style_msg_counts[gid] += 1
            if clean_ambient:
                self._member_vibes[(gid, message.author.id)].append(clean_ambient[:180])
                if self.bot.user not in message.mentions:
                    ambient_entry = clean_ambient[:140]
                    if message.attachments:
                        ambient_entry = f"{ambient_entry} [attachment]".strip()
                    self._ambient_buffers[message.channel.id].append(
                        wrap_untrusted_context(message.author.display_name, ambient_entry)
                    )
                    amb_vibe = analyze_turn_vibe(
                        clean_ambient,
                        list(self._member_vibes[(gid, message.author.id)]),
                        list(self._ambient_buffers[message.channel.id]),
                    )
                    await self._maybe_ambient_react(message, amb_vibe)
            if self._style_msg_counts[gid] >= 15:
                self._style_msg_counts[gid] = 0
                snap = analyze_chat_messages(list(self._style_buffers[gid]))
                if snap.sample_count > 0:
                    async with self.bot.db.session() as session:
                        prof = await get_or_create_style_profile(session, gid)
                        prof.casing_style = snap.casing_style
                        prof.punctuation_style = snap.punctuation_style
                        prof.avg_words = snap.avg_words
                        existing_learned = decode_slang_list(prof.top_slang_json)
                        merged_slang = list(dict.fromkeys([*snap.top_slang, *existing_learned]))[:24]
                        prof.top_slang_json = json.dumps(merged_slang)
                        prof.top_emotes_json = json.dumps(snap.top_emotes)
                        prof.sample_count = snap.sample_count

        cleaned_raw = re.sub(rf"<@!?{self.bot.user.id}>", "", message.content or "").strip()
        explicit_ping = self.bot.user in message.mentions
        organic_lurk = False
        if not explicit_ping and message.guild is not None:
            if not cleaned_raw.startswith(("/", "!")) and self._should_lurk_reply(message, cleaned_raw):
                organic_lurk = True
            else:
                return

        if message.id in getattr(self.bot, "_vc_handled_ids", ()):
            return

        # Delegate live voice-channel chat to SpeechCog unless the admin asked for a server edit (/do)
        speech_cog = self.bot.get_cog("SpeechCog")
        if (
            speech_cog is not None
            and hasattr(speech_cog, "should_handle_vc_message")
            and speech_cog.should_handle_vc_message(message)
            and not looks_like_operator_command(cleaned_raw)
        ):
            return

        cleaned = await self._describe_message_context(message, cleaned_raw)
        if not explicit_ping and organic_lurk and looks_like_operator_command(cleaned_raw):
            return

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
                if explicit_ping:
                    await message.reply(reason, mention_author=False)
                return

            is_priv, _ = is_operator_authorized(auth, self.bot.settings, gcfg)
            if explicit_ping and looks_like_operator_command(cleaned_raw):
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

            blocked_personal, refusal = check_off_topic_personal_work(cleaned_raw, is_priv)
            if blocked_personal:
                if organic_lurk:
                    return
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
                if organic_lurk:
                    return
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

            ambient_lines = list(self._ambient_buffers[message.channel.id])[-6:]
            ambient_context = "\n".join(ambient_lines)
            live_snap = analyze_chat_messages(
                [*list(self._style_buffers[message.guild.id])[-25:], *[ln.split(": ", 1)[-1] for ln in ambient_lines]]
            )
            turn_vibe = analyze_turn_vibe(
                cleaned_raw or cleaned,
                user_recent=list(self._member_vibes[(message.guild.id, message.author.id)]),
                channel_recent=ambient_lines,
            )
            live_emotes = self._pick_guild_emotes(message.guild, limit=8)

            history = await get_recent_conversation(
                session, message.guild.id, message.channel.id, limit=8, max_age_minutes=12
            )
            messages_payload: list[dict[str, str]] = []
            seen_assistant_lines: set[str] = set()
            for h in history:
                if h.role == "assistant":
                    norm_line = h.content.strip().lower()
                    if is_low_effort_stub(h.content) or norm_line in seen_assistant_lines:
                        continue
                    seen_assistant_lines.add(norm_line)
                    messages_payload.append({"role": "assistant", "content": h.content})
                else:
                    messages_payload.append({"role": "user", "content": wrap_untrusted_context(h.author_name, h.content)})
            messages_payload.append({"role": "user", "content": wrap_untrusted_context(message.author.display_name, cleaned)})

            sys_prompt = build_chat_system_prompt(
                message.guild.name,
                gcfg,
                style,
                is_priv,
                ambient_context=ambient_context,
                turn_vibe=turn_vibe,
                live_snap=live_snap,
                live_emotes=live_emotes,
            )

            force_clean_case = turn_vibe.mode == "warm_nice"
            try:
                async with message.channel.typing():
                    ai_resp = await self.bot.ai_provider.chat(
                        sys_prompt,
                        messages_payload,
                        max(budget.max_output_tokens, 500),
                    )
                    in_tok, out_tok = ai_resp.input_tokens, ai_resp.output_tokens
                    reply = sanitize_human_reply(
                        ai_resp.text,
                        casing_style=style.casing_style,
                        force_natural_case=force_clean_case,
                    )

                    # Retry if stub, fake RP, or verbatim repeat of a recent assistant reply
                    is_echo = reply.strip().lower() in seen_assistant_lines
                    if is_low_effort_stub(reply, cleaned_raw) or is_echo:
                        retry_sys = (
                            f"{sys_prompt}\n\n"
                            "CRITICAL FIX: Never repeat an old line, write a 1-word stub, or do fake goblin/bot RP. "
                            "Answer what the user actually said in clean, fluent, natural English (1 to 2 punchy sentences)."
                        )
                        retry_resp = await self.bot.ai_provider.chat(
                            retry_sys,
                            [*messages_payload, {"role": "user", "content": f"Answer naturally and directly without repeating old lines: {cleaned}"}],
                            max(budget.max_output_tokens, 520),
                        )
                        in_tok += retry_resp.input_tokens
                        out_tok += retry_resp.output_tokens
                        ai_resp = retry_resp
                        retry_reply = sanitize_human_reply(
                            retry_resp.text,
                            casing_style=style.casing_style,
                            force_natural_case=force_clean_case,
                        )
                        if not is_low_effort_stub(retry_reply, cleaned_raw) or (
                            len(retry_reply.split()) > len(reply.split()) and not is_low_effort_stub(retry_reply)
                        ):
                            reply = retry_reply
                        if is_low_effort_stub(reply, cleaned_raw):
                            reply = "Give me something actual to work with here instead of dry static."
            except Exception:
                self.bot.log.exception("AI chat generation failed in guild %s channel %s", message.guild.id, message.channel.id)
                if explicit_ping:
                    await message.reply("My brain lagged for a second, say that again.", mention_author=False)
                return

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
            bubbles = split_human_bubbles(reply) or [reply]

            await append_conversation_memory(
                session, message.guild.id, message.channel.id, message.author.id,
                message.author.display_name, "user", cleaned
            )
            await append_conversation_memory(
                session, message.guild.id, message.channel.id, self.bot.user.id,
                "koshur boi", "assistant", " ".join(bubbles)
            )

        now_spoken = time.monotonic()
        self._last_bot_spoke_at[message.channel.id] = now_spoken
        self._last_convo_partner[message.channel.id] = (message.author.id, now_spoken)
        self._unanswered_lurks[message.channel.id] = 1 if organic_lurk else 0

        async with message.channel.typing():
            await asyncio.sleep(min(1.15, 0.4 + len(bubbles[0]) * 0.015))
        if explicit_ping:
            await message.reply(bubbles[0][:1900], mention_author=False)
        else:
            await message.channel.send(bubbles[0][:1900])
        if len(bubbles) > 1:
            async with message.channel.typing():
                await asyncio.sleep(min(1.2, 0.45 + len(bubbles[1]) * 0.018))
            await message.channel.send(bubbles[1][:1900])


async def setup(bot) -> None:
    await bot.add_cog(OperatorCog(bot))
