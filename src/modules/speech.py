"""Module #27: Human-Like Voice Chat AI, Expressive Neural TTS (/vc-join, /vc-chat, /speak), Voice Clips & Groq Whisper."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import shutil
import tempfile
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path

import discord
import discord.voice_client as vc_mod
import edge_tts
import httpx
from discord import app_commands
from discord.ext import commands

from src.config import Settings
from src.db.repository import (
    append_conversation_memory,
    get_or_create_guild,
    get_or_create_speech_config,
    get_or_create_style_profile,
    get_recent_conversation,
    is_module_enabled,
)
from src.persona import (
    analyze_turn_vibe,
    build_voice_chat_system_prompt,
    format_for_human_speech,
    is_low_effort_stub,
    sanitize_human_reply,
)
from src.security import (
    AuthContext,
    check_off_topic_personal_work,
    is_operator_authorized,
    is_public_ai_authorized,
)
from src.workflows import WorkflowContext

VOICE_CHOICES: tuple[tuple[str, str], ...] = (
    ("Brian — Casual Human Male (Default)", "en-US-BrianMultilingualNeural"),
    ("Andrew — Warm Authentic Male", "en-US-AndrewMultilingualNeural"),
    ("Prabhat — Desi / Kashmiri Male", "en-IN-PrabhatNeural"),
    ("Ava — Expressive Natural Female", "en-US-AvaMultilingualNeural"),
    ("Emma — Conversational Female", "en-US-EmmaMultilingualNeural"),
    ("Neerja — Expressive Female", "en-IN-NeerjaExpressiveNeural"),
    ("Ryan — UK Dry Wit Male", "en-GB-RyanNeural"),
    ("Orpheus Troy — Expressive Groq (requires Groq terms)", "orpheus:troy"),
    ("Orpheus Daniel — Expressive Groq (requires Groq terms)", "orpheus:daniel"),
)

_ORPHEUS_COOLDOWN_UNTIL: float = 0.0
_VC_SPEAK_LOCKS: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
log = logging.getLogger("omnidiscord")


def _resolve_ffmpeg_exe() -> str | None:
    """Find system `ffmpeg` first, or fall back to bundled `imageio-ffmpeg` on Windows/macOS."""
    sys_exe = shutil.which("ffmpeg")
    if sys_exe:
        return sys_exe
    try:
        import imageio_ffmpeg  # type: ignore[import-not-found]

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        return str(bundled) if bundled and Path(bundled).exists() else None
    except Exception:
        return None


def _split_speech_chunks(text: str, max_chars: int = 380) -> list[str]:
    """Split long speech cleanly along sentence/clause boundaries so nothing gets cut off."""
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return [cleaned] if cleaned else []
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    chunks: list[str] = []
    current = ""
    for sent in sentences:
        if len(sent) > max_chars:
            for i in range(0, len(sent), max_chars):
                part = sent[i : i + max_chars].strip()
                if part:
                    if current:
                        chunks.append(current)
                        current = ""
                    chunks.append(part)
            continue
        if len(current) + len(sent) + 1 <= max_chars:
            current = f"{current} {sent}".strip()
        else:
            if current:
                chunks.append(current)
            current = sent
    if current:
        chunks.append(current)
    return chunks[:4] or [cleaned[:max_chars]]


def _prosody_for_vibe(vibe_mode: str) -> tuple[str, str]:
    """Adjust Edge Neural rate & pitch dynamically so speech sounds alive, not monotone."""
    if vibe_mode == "roast_edgy":
        return "+6%", "-2Hz"
    if vibe_mode == "hype_slang":
        return "+8%", "+2Hz"
    if vibe_mode == "warm_nice":
        return "+0%", "+0Hz"
    return "+3%", "+0Hz"


async def _try_orpheus_tts(text: str, voice_id: str, settings: Settings | None) -> Path | None:
    """Optionally synthesize expressive Groq Orpheus WAV when API key & model terms are active."""
    global _ORPHEUS_COOLDOWN_UNTIL
    if settings is None or time.monotonic() < _ORPHEUS_COOLDOWN_UNTIL:
        return None
    raw_keys = settings.groq_api_key.get_secret_value()
    keys = [k.strip() for k in raw_keys.split(",") if k.strip()]
    if not keys:
        return None

    clean_voice = voice_id.removeprefix("orpheus:").strip() or "troy"
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                "https://api.groq.com/openai/v1/audio/speech",
                headers={"Authorization": f"Bearer {keys[0]}"},
                json={
                    "model": "canopylabs/orpheus-v1-english",
                    "voice": clean_voice,
                    "input": text[:450],
                    "response_format": "wav",
                },
            )
            if resp.status_code == 200 and resp.content:
                out = Path(tempfile.gettempdir()) / f"omni_orpheus_{uuid.uuid4().hex[:10]}.wav"
                out.write_bytes(resp.content)
                return out
            if resp.status_code in (400, 403, 404):
                _ORPHEUS_COOLDOWN_UNTIL = time.monotonic() + 600.0
    except Exception:
        pass
    return None


async def synthesize_tts_mp3(
    text: str,
    voice_name: str = "en-US-BrianMultilingualNeural",
    vibe_mode: str = "balanced_homie",
    settings: Settings | None = None,
) -> Path:
    """Generate expressive human neural speech (.wav via Orpheus if enabled, else .mp3 via Edge Neural)."""
    clean_text = format_for_human_speech(text)
    if voice_name.startswith("orpheus:"):
        wav = await _try_orpheus_tts(clean_text, voice_name, settings)
        if wav is not None:
            return wav
        edge_voice = "en-US-BrianMultilingualNeural"
    else:
        edge_voice = voice_name or "en-US-BrianMultilingualNeural"

    rate, pitch = _prosody_for_vibe(vibe_mode)
    tmp = Path(tempfile.gettempdir()) / f"omni_tts_{uuid.uuid4().hex[:10]}.mp3"
    speakable = clean_text[:480]
    if not any(ch.isalnum() for ch in speakable):
        speakable = "yo what's good"

    last_exc: Exception | None = None
    for candidate_voice in (edge_voice, "en-US-AndrewMultilingualNeural"):
        try:
            communicate = edge_tts.Communicate(speakable, voice=candidate_voice, rate=rate, pitch=pitch)
            await communicate.save(str(tmp))
            if tmp.exists() and tmp.stat().st_size > 0:
                return tmp
        except Exception as exc:
            last_exc = exc
            log.warning("Edge TTS failed with voice=%s (%s); retrying fallback", candidate_voice, exc)
    if last_exc is not None:
        raise last_exc
    return tmp


async def speak_text_in_channel(
    channel: discord.VoiceChannel | discord.StageChannel,
    text: str,
    voice_name: str = "en-US-BrianMultilingualNeural",
    vibe_mode: str = "balanced_homie",
    settings: Settings | None = None,
    interrupt: bool = False,
) -> tuple[bool, str]:
    """Synthesize clean human-sounding speech chunks and play them completely inside a voice channel."""
    ffmpeg_exe = _resolve_ffmpeg_exe()
    if ffmpeg_exe is None:
        return (
            False,
            "TTS audio generated, but `ffmpeg` isn't installed on this machine yet for live voice-channel playback.",
        )

    spoken = format_for_human_speech(text, guild=channel.guild)
    if not spoken:
        return False, "Nothing speakable in that message."

    chunks = _split_speech_chunks(spoken, max_chars=380)
    audio_paths: list[Path] = []
    lock = _VC_SPEAK_LOCKS[channel.guild.id]
    try:
        for chunk in chunks:
            audio_paths.append(await synthesize_tts_mp3(chunk, voice_name, vibe_mode=vibe_mode, settings=settings))

        async with lock:
            vc = channel.guild.voice_client
            if isinstance(vc, discord.VoiceClient) and not vc.is_connected():
                with contextlib.suppress(Exception):
                    await vc.disconnect(force=True)
                vc = None
            if vc is None or not isinstance(vc, discord.VoiceClient):
                vc = await channel.connect(timeout=20.0, reconnect=True)
            elif vc.channel != channel:
                await vc.move_to(channel)

            if (
                isinstance(channel, discord.StageChannel)
                and channel.guild.me
                and channel.guild.me.voice
                and channel.guild.me.voice.suppress
            ):
                with contextlib.suppress(discord.HTTPException):
                    await channel.guild.me.edit(suppress=False)

            if interrupt and vc.is_playing():
                vc.stop()
                await asyncio.sleep(0.1)

            loop = asyncio.get_running_loop()
            for chunk_idx, audio_path in enumerate(audio_paths):
                if not vc.is_connected():
                    vc = await channel.connect(timeout=20.0, reconnect=True)
                done_event = asyncio.Event()
                play_errors: list[Exception] = []

                def _after(err: Exception | None, ev: asyncio.Event = done_event, errs: list[Exception] = play_errors) -> None:
                    if err is not None:
                        errs.append(err)
                    loop.call_soon_threadsafe(ev.set)

                chunk_len = len(chunks[chunk_idx]) if chunk_idx < len(chunks) else 200
                timeout_sec = max(35.0, chunk_len * 0.14 + 15.0)
                vc.play(discord.FFmpegPCMAudio(str(audio_path), executable=ffmpeg_exe), after=_after)
                await asyncio.wait_for(done_event.wait(), timeout=timeout_sec)
                if play_errors:
                    raise play_errors[0]
        return True, f"Spoke aloud in <#{channel.id}>."
    except Exception as exc:
        log.exception("Voice playback error in guild %s channel %s", channel.guild.id, channel.id)
        err_txt = str(exc)
        if "dave" in err_txt.lower():
            return False, "Discord voice encryption (`davey`) failed — check `davey` install."
        return False, f"Voice playback failed: {exc}"
    finally:
        for p in audio_paths:
            p.unlink(missing_ok=True)


async def transcribe_audio_attachment(attachment: discord.Attachment, settings: Settings) -> str | None:
    """Transcribe a Discord voice note (.ogg/.mp3/.wav) via free Groq Whisper, OpenAI, or local faster-whisper."""
    if settings.whisper_mode == "off":
        return None
    audio_bytes = await attachment.read()
    suffix = Path(attachment.filename).suffix or ".ogg"

    if settings.whisper_mode in {"auto", "groq"}:
        keys = [k.strip() for k in settings.groq_api_key.get_secret_value().split(",") if k.strip()]
        if keys:
            async with httpx.AsyncClient(timeout=45.0) as client:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {keys[0]}"},
                    data={"model": "whisper-large-v3-turbo"},
                    files={"file": (attachment.filename or f"voice{suffix}", audio_bytes, "audio/ogg")},
                )
                if resp.status_code == 200:
                    txt = str(resp.json().get("text", "")).strip()
                    if txt:
                        return txt
        if settings.whisper_mode == "groq":
            return None

    if settings.whisper_mode in {"auto", "openai"}:
        api_key = settings.openai_api_key.get_secret_value()
        if api_key:
            async with httpx.AsyncClient(timeout=45.0) as client:
                resp = await client.post(
                    "https://api.openai.com/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    data={"model": "whisper-1"},
                    files={"file": (attachment.filename or f"voice{suffix}", audio_bytes, "audio/ogg")},
                )
                if resp.status_code == 200:
                    return str(resp.json().get("text", "")).strip() or None
        if settings.whisper_mode == "openai":
            return None

    if settings.whisper_mode in {"auto", "local"}:
        try:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]
        except ImportError:
            return None
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
            tf.write(audio_bytes)
            tmp_path = Path(tf.name)
        try:
            model = WhisperModel("tiny", device="cpu", compute_type="int8")
            segments, _ = model.transcribe(str(tmp_path))
            return " ".join(seg.text.strip() for seg in segments).strip() or None
        finally:
            tmp_path.unlink(missing_ok=True)
    return None


class SpeechCog(commands.Cog):
    """Live Human Voice Chat AI (/vc-join, /vc-chat, /vc-talk), Expressive TTS, Voice Clips & Whisper."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self._active_vc_channels: dict[int, int] = {}
        self._vc_talk_mode: dict[int, str] = {}  # all | mentions | off
        self._vc_greet_joins: dict[int, bool] = {}
        self._vc_last_greet_at: dict[int, float] = {}
        if not hasattr(self.bot, "_vc_handled_ids"):
            self.bot._vc_handled_ids = deque(maxlen=200)

    async def cog_load(self) -> None:
        log.info(
            "SpeechCog ready: has_dave=%s, ffmpeg=%s, whisper_mode=%s",
            getattr(vc_mod, "has_dave", False),
            bool(_resolve_ffmpeg_exe()),
            self.bot.settings.whisper_mode,
        )

    def should_handle_vc_message(self, message: discord.Message) -> bool:
        """Tell OperatorCog when SpeechCog owns replying aloud inside active VC chat."""
        if message.guild is None:
            return False
        vc = message.guild.voice_client
        if not isinstance(vc, discord.VoiceClient) or not vc.is_connected():
            return False

        if isinstance(message.channel, (discord.VoiceChannel, discord.StageChannel)) and vc.channel == message.channel:
            mode = self._vc_talk_mode.get(message.guild.id, "all")
            if mode == "off":
                return False
            return not (mode == "mentions" and (self.bot.user is None or self.bot.user not in message.mentions))

        if (
            self.bot.user is not None
            and self.bot.user in message.mentions
            and isinstance(message.author, discord.Member)
            and message.author.voice is not None
            and message.author.voice.channel == vc.channel
        ):
            low = (message.content or "").lower()
            if re.search(r"\b(?:say|speak|talk)\s+(?:in\s+vc|out\s+loud|aloud|this)\b", low):
                return True
        return False

    async def _generate_and_speak_ai_reply(
        self,
        guild: discord.Guild,
        vc_channel: discord.VoiceChannel | discord.StageChannel,
        member: discord.Member,
        prompt_text: str,
        channel_for_memory_id: int | None = None,
    ) -> tuple[bool, str, str]:
        """Generate a voice-optimized chaotic/human reply and speak it aloud inside `vc_channel`."""
        auth = AuthContext(
            user_id=member.id,
            guild_id=guild.id,
            guild_owner_id=guild.owner_id,
            role_ids={r.id for r in member.roles},
            channel_id=vc_channel.id,
            is_dm=False,
            has_manage_guild=member.guild_permissions.manage_guild,
            has_administrator=member.guild_permissions.administrator,
        )
        async with self.bot.db.session() as session:
            gcfg = await get_or_create_guild(
                session,
                guild.id,
                default_persona_preset=self.bot.settings.default_persona_preset,
                default_profanity_mode=self.bot.settings.default_profanity_mode,
                default_ai_access_mode=self.bot.settings.ai_access_mode,
            )
            ok, reason = is_public_ai_authorized(auth, self.bot.settings, gcfg)
            if not ok:
                return False, reason, ""
            is_priv, _ = is_operator_authorized(auth, self.bot.settings, gcfg)
            blocked_personal, refusal = check_off_topic_personal_work(prompt_text, is_priv)
            if blocked_personal:
                return False, refusal, ""
            budget = await self.bot.budget_limiter.check_and_prepare(
                session, guild.id, member.id, is_privileged=is_priv, prompt_text=prompt_text
            )
            if not budget.allowed:
                return False, budget.reason, ""

            speech_cfg = await get_or_create_speech_config(
                session, guild.id, default_voice=self.bot.settings.tts_default_voice
            )
            style = await get_or_create_style_profile(session, guild.id)
            turn_vibe = analyze_turn_vibe(prompt_text)

            mem_ch_id = channel_for_memory_id or vc_channel.id
            history = await get_recent_conversation(session, guild.id, mem_ch_id, limit=6)
            payload: list[dict[str, str]] = [
                {
                    "role": h.role,
                    "content": f"{h.author_name}: {h.content}" if h.role == "user" else h.content,
                }
                for h in history
                if not (h.role == "assistant" and is_low_effort_stub(h.content))
            ]
            payload.append({"role": "user", "content": f"{member.display_name}: {prompt_text}"})

            sys_prompt = build_voice_chat_system_prompt(
                guild.name,
                gcfg,
                style,
                turn_vibe=turn_vibe,
                vc_name=vc_channel.name,
            )
            ai_resp = await self.bot.ai_provider.chat(sys_prompt, payload, max(budget.max_output_tokens, 360))
            in_tok, out_tok = ai_resp.input_tokens, ai_resp.output_tokens
            reply = sanitize_human_reply(
                ai_resp.text,
                casing_style="mixed",
                force_natural_case=(turn_vibe.mode == "warm_nice"),
            )
            if is_low_effort_stub(reply, prompt_text):
                retry_resp = await self.bot.ai_provider.chat(
                    sys_prompt + "\nSpeak a full punchy 1-2 sentence response aloud, never 1 word.",
                    payload,
                    380,
                )
                in_tok += retry_resp.input_tokens
                out_tok += retry_resp.output_tokens
                ai_resp = retry_resp
                retry_reply = sanitize_human_reply(retry_resp.text, casing_style="mixed")
                if not is_low_effort_stub(retry_reply, prompt_text):
                    reply = retry_reply

            spoken_reply = format_for_human_speech(reply, guild=guild)
            await self.bot.budget_limiter.record_usage(
                session, guild.id, member.id, ai_resp.provider, ai_resp.model, in_tok, out_tok
            )
            await append_conversation_memory(
                session, guild.id, mem_ch_id, member.id, member.display_name, "user", prompt_text
            )
            if self.bot.user is not None:
                await append_conversation_memory(
                    session, guild.id, mem_ch_id, self.bot.user.id, "koshur boi", "assistant", spoken_reply
                )
            voice_name = speech_cfg.tts_voice

        ok_speak, speak_msg = await speak_text_in_channel(
            vc_channel,
            spoken_reply,
            voice_name=voice_name,
            vibe_mode=turn_vibe.mode,
            settings=self.bot.settings,
        )
        return ok_speak, (spoken_reply if ok_speak else speak_msg), speak_msg

    @app_commands.command(name="vc-join", description="Pull koshur boi into your voice channel so he talks out loud like a real homie.")
    @app_commands.guild_only()
    @app_commands.choices(
        auto_reply=[
            app_commands.Choice(name="Reply to every message in VC chat (Default)", value="all"),
            app_commands.Choice(name="Reply only when @koshur boi is mentioned", value="mentions"),
            app_commands.Choice(name="Manual /speak & /vc-chat only", value="off"),
        ]
    )
    async def vc_join_cmd(
        self,
        interaction: discord.Interaction,
        channel: discord.VoiceChannel | None = None,
        auto_reply: str = "all",
    ) -> None:
        assert interaction.guild is not None
        assert isinstance(interaction.user, discord.Member)
        target_vc = channel or (interaction.user.voice.channel if interaction.user.voice else None)
        if not isinstance(target_vc, (discord.VoiceChannel, discord.StageChannel)):
            await interaction.response.send_message("Hop in a voice channel first or pick one.", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        self._active_vc_channels[interaction.guild.id] = target_vc.id
        self._vc_talk_mode[interaction.guild.id] = auto_reply
        self._vc_greet_joins.setdefault(interaction.guild.id, True)

        async with self.bot.db.session() as session:
            cfg = await get_or_create_speech_config(
                session, interaction.guild.id, default_voice=self.bot.settings.tts_default_voice
            )
            voice = cfg.tts_voice
        ok, msg = await speak_text_in_channel(
            target_vc,
            f"Yo what's good {interaction.user.display_name}, I just hopped in the call. Drop whatever you want in VC chat and I'll talk right back.",
            voice_name=voice,
            vibe_mode="hype_slang",
            settings=self.bot.settings,
        )
        if ok:
            await interaction.followup.send(
                f"Joined <#{target_vc.id}> with **Live Voice Mode (`{auto_reply}`)** using `{voice}`! "
                f"Type inside <#{target_vc.id}>'s VC chat or run `/vc-chat` to hear me talk out loud."
            )
        else:
            await interaction.followup.send(msg, ephemeral=True)

    @app_commands.command(name="vc-chat", description="Make koshur boi think of a human response and speak it out loud in voice chat.")
    @app_commands.guild_only()
    async def vc_chat_cmd(
        self,
        interaction: discord.Interaction,
        message: str,
        channel: discord.VoiceChannel | None = None,
    ) -> None:
        assert interaction.guild is not None
        assert isinstance(interaction.user, discord.Member)
        vc = interaction.guild.voice_client
        current_vc = vc.channel if isinstance(vc, discord.VoiceClient) and vc.is_connected() else None
        target_vc = (
            channel
            or (interaction.user.voice.channel if interaction.user.voice else None)
            or (current_vc if isinstance(current_vc, (discord.VoiceChannel, discord.StageChannel)) else None)
        )
        if not isinstance(target_vc, (discord.VoiceChannel, discord.StageChannel)):
            await interaction.response.send_message("Join a voice channel (or pick one) first.", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        self._active_vc_channels[interaction.guild.id] = target_vc.id
        ok, reply_or_err, _ = await self._generate_and_speak_ai_reply(
            interaction.guild,
            target_vc,
            interaction.user,
            message,
            channel_for_memory_id=interaction.channel_id,
        )
        if ok:
            await interaction.followup.send(f"🔊 **In <#{target_vc.id}>:** {reply_or_err[:1800]}")
        else:
            await interaction.followup.send(reply_or_err, ephemeral=True)

    @app_commands.command(name="vc-talk", description="Configure how koshur boi talks in voice chat and greets people joining.")
    @app_commands.guild_only()
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="Reply out loud to every VC chat message", value="all"),
            app_commands.Choice(name="Reply out loud only on @mentions", value="mentions"),
            app_commands.Choice(name="Off (manual /speak & /vc-chat only)", value="off"),
        ]
    )
    async def vc_talk_cmd(
        self,
        interaction: discord.Interaction,
        mode: str,
        greet_on_join: bool | None = None,
    ) -> None:
        assert interaction.guild is not None
        self._vc_talk_mode[interaction.guild.id] = mode
        if greet_on_join is not None:
            self._vc_greet_joins[interaction.guild.id] = greet_on_join
        greet_state = self._vc_greet_joins.get(interaction.guild.id, True)
        await interaction.response.send_message(
            f"VC talk mode set to **`{mode}`** · Greet people joining VC: **`{'ON' if greet_state else 'OFF'}`**.",
            ephemeral=True,
        )

    @app_commands.command(name="speak", description="Make the bot speak exact words aloud inside your current voice channel.")
    @app_commands.guild_only()
    async def speak_cmd(
        self,
        interaction: discord.Interaction,
        text: str,
        channel: discord.VoiceChannel | None = None,
    ) -> None:
        assert interaction.guild is not None
        assert isinstance(interaction.user, discord.Member)
        target_vc = channel or (interaction.user.voice.channel if interaction.user.voice else None)
        if target_vc is None:
            await interaction.response.send_message("Join a voice channel or pick one first.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.bot.db.session() as session:
            cfg = await get_or_create_speech_config(
                session, interaction.guild.id, default_voice=self.bot.settings.tts_default_voice
            )
            voice = cfg.tts_voice
        ok, msg = await speak_text_in_channel(target_vc, text, voice, settings=self.bot.settings)
        await interaction.followup.send(msg if ok else msg, ephemeral=True)

    @app_commands.command(name="voice-clip", description="Send a human-sounding voice-clip audio message (either exact text or an AI reply).")
    async def voice_clip_cmd(
        self,
        interaction: discord.Interaction,
        text: str,
        ai_reply: bool = False,
    ) -> None:
        await interaction.response.defer(thinking=True)
        voice = self.bot.settings.tts_default_voice
        spoken_text = text
        vibe_mode = "balanced_homie"

        if interaction.guild and isinstance(interaction.user, discord.Member):
            async with self.bot.db.session() as session:
                speech_cfg = await get_or_create_speech_config(
                    session, interaction.guild.id, default_voice=self.bot.settings.tts_default_voice
                )
                voice = speech_cfg.tts_voice
                if ai_reply:
                    gcfg = await get_or_create_guild(
                        session,
                        interaction.guild.id,
                        default_persona_preset=self.bot.settings.default_persona_preset,
                        default_profanity_mode=self.bot.settings.default_profanity_mode,
                        default_ai_access_mode=self.bot.settings.ai_access_mode,
                    )
                    style = await get_or_create_style_profile(session, interaction.guild.id)
                    turn_vibe = analyze_turn_vibe(text)
                    vibe_mode = turn_vibe.mode
                    sys_prompt = build_voice_chat_system_prompt(
                        interaction.guild.name, gcfg, style, turn_vibe=turn_vibe, vc_name="Voice Clip"
                    )
                    ai_resp = await self.bot.ai_provider.chat(
                        sys_prompt,
                        [{"role": "user", "content": f"{interaction.user.display_name}: {text}"}],
                        360,
                    )
                    spoken_text = format_for_human_speech(
                        sanitize_human_reply(ai_resp.text, force_natural_case=(vibe_mode == "warm_nice")),
                        guild=interaction.guild,
                    )

        audio_file = await synthesize_tts_mp3(
            spoken_text, voice, vibe_mode=vibe_mode, settings=self.bot.settings
        )
        try:
            ext = audio_file.suffix or ".mp3"
            clip = discord.File(str(audio_file), filename=f"koshur_boi_voice{ext}")
            if ai_reply:
                await interaction.followup.send(content=f"*🎙️ {spoken_text[:300]}*", file=clip)
            else:
                await interaction.followup.send(file=clip)
        finally:
            audio_file.unlink(missing_ok=True)

    @app_commands.command(name="tts-setup", description="Pick koshur boi's human voice, No-Mic VC bridge, and voice-note transcriber.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(voice=[app_commands.Choice(name=label, value=val) for label, val in VOICE_CHOICES])
    async def tts_setup_cmd(
        self,
        interaction: discord.Interaction,
        voice: str | None = None,
        no_mic_channel: discord.TextChannel | None = None,
        auto_transcribe_voice_notes: bool | None = None,
    ) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            cfg = await get_or_create_speech_config(
                session, interaction.guild.id, default_voice=self.bot.settings.tts_default_voice
            )
            if voice is not None:
                cfg.tts_voice = voice
            if no_mic_channel is not None:
                cfg.bridge_text_channel_id = no_mic_channel.id
            if auto_transcribe_voice_notes is not None:
                cfg.auto_transcribe_voice_notes = auto_transcribe_voice_notes
        await interaction.response.send_message(
            f"Saved speech settings (voice=`{cfg.tts_voice}`, whisper_mode=`{self.bot.settings.whisper_mode}`).",
            ephemeral=True,
        )

    @app_commands.command(name="leave-vc", description="Disconnect the bot from voice chat.")
    @app_commands.guild_only()
    async def leave_vc_cmd(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        self._active_vc_channels.pop(interaction.guild.id, None)
        if interaction.guild.voice_client:
            await interaction.guild.voice_client.disconnect(force=True)
            await interaction.response.send_message("Left voice chat.", ephemeral=True)
            return
        await interaction.response.send_message("I'm not in a voice channel.", ephemeral=True)

    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        if member.bot:
            return
        vc = member.guild.voice_client
        if not isinstance(vc, discord.VoiceClient) or not vc.is_connected():
            return

        # Leave automatically once all humans leave the call
        if before.channel is not None and vc.channel == before.channel:
            humans_left = [m for m in before.channel.members if not m.bot]
            if not humans_left:
                self._active_vc_channels.pop(member.guild.id, None)
                await vc.disconnect(force=False)
                return

        # Speak a brief human welcome/banter line when someone hops into our active VC
        if (
            after.channel is not None
            and before.channel != after.channel
            and vc.channel == after.channel
            and isinstance(after.channel, (discord.VoiceChannel, discord.StageChannel))
            and self._vc_greet_joins.get(member.guild.id, True)
            and (time.monotonic() - self._vc_last_greet_at.get(member.guild.id, 0.0)) >= 12.0
        ):
            self._vc_last_greet_at[member.guild.id] = time.monotonic()
            async with self.bot.db.session() as session:
                cfg = await get_or_create_speech_config(
                    session, member.guild.id, default_voice=self.bot.settings.tts_default_voice
                )
                voice = cfg.tts_voice
            await speak_text_in_channel(
                after.channel,
                f"Yo {member.display_name} just pulled up, what's the move?",
                voice_name=voice,
                vibe_mode="hype_slang",
                settings=self.bot.settings,
            )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None or not isinstance(message.author, discord.Member):
            return
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, message.guild.id, "speech"):
                return
            cfg = await get_or_create_speech_config(
                session, message.guild.id, default_voice=self.bot.settings.tts_default_voice
            )

            # 1. Live AI Voice Conversation inside VC chat (or explicit speak-in-vc ping)
            if self.should_handle_vc_message(message) and message.content and not message.content.startswith(("/", "!")):
                cleaned = re.sub(r"<@!?\d+>", "", message.content).strip()
                vc = message.guild.voice_client
                target_vc = (
                    message.channel
                    if isinstance(message.channel, (discord.VoiceChannel, discord.StageChannel))
                    else (vc.channel if isinstance(vc, discord.VoiceClient) and isinstance(vc.channel, (discord.VoiceChannel, discord.StageChannel)) else None)
                )
                if cleaned and target_vc is not None:
                    self.bot._vc_handled_ids.append(message.id)
                    ok_speak, spoken_or_err, _ = await self._generate_and_speak_ai_reply(
                        message.guild,
                        target_vc,
                        message.author,
                        cleaned,
                        channel_for_memory_id=message.channel.id,
                    )
                    if ok_speak:
                        with contextlib.suppress(discord.HTTPException):
                            await message.add_reaction("🔊")
                    else:
                        await message.reply(spoken_or_err[:500], mention_author=False)
                    return

            # 2. Classic No-Mic VC Bridge (exact readout when bridge channel is configured)
            if (
                cfg.bridge_text_channel_id
                and message.channel.id == cfg.bridge_text_channel_id
                and message.author.voice
                and message.author.voice.channel
                and message.content.strip()
            ):
                await speak_text_in_channel(
                    message.author.voice.channel,
                    message.content.strip(),
                    cfg.tts_voice,
                    settings=self.bot.settings,
                )

            # 3. Voice-Note (.ogg) Auto-Transcriber via free Groq Whisper (plus optional VC spoken reply!)
            if cfg.auto_transcribe_voice_notes and message.attachments:
                for att in message.attachments:
                    if att.filename.endswith((".ogg", ".mp3", ".wav", ".m4a")):
                        await self.bot.workflows.dispatch(
                            session,
                            WorkflowContext(
                                guild=message.guild,
                                trigger_type="voice_message_sent",
                                member=message.author,
                                channel=message.channel,
                                message=message,
                            ),
                        )
                        transcript = await transcribe_audio_attachment(att, self.bot.settings)
                        if transcript:
                            await message.reply(f"**Voice note:** {transcript[:1800]}", mention_author=False)
                            vc = message.guild.voice_client
                            if (
                                isinstance(vc, discord.VoiceClient)
                                and vc.is_connected()
                                and isinstance(vc.channel, (discord.VoiceChannel, discord.StageChannel))
                                and message.author.voice
                                and message.author.voice.channel == vc.channel
                            ):
                                await self._generate_and_speak_ai_reply(
                                    message.guild,
                                    vc.channel,
                                    message.author,
                                    transcript,
                                    channel_for_memory_id=message.channel.id,
                                )
                        break


async def setup(bot) -> None:
    await bot.add_cog(SpeechCog(bot))
