"""Module #27: Voice, Neural TTS (/speak, No-Mic VC Bridge, Pomodoro), Voice-Clip Replies & Voice-Note Transcriber."""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import tempfile
from pathlib import Path

import discord
import edge_tts
import httpx
from discord import app_commands
from discord.ext import commands

from src.config import Settings
from src.db.repository import get_or_create_speech_config, is_module_enabled
from src.workflows import WorkflowContext

VOICE_CHOICES: tuple[tuple[str, str], ...] = (
    ("Andrew (Natural US Male)", "en-US-AndrewNeural"),
    ("Ava (Natural US Female)", "en-US-AvaNeural"),
    ("Ryan (UK Male)", "en-GB-RyanNeural"),
    ("Sonia (UK Female)", "en-GB-SoniaNeural"),
)


async def synthesize_tts_mp3(text: str, voice_name: str = "en-US-AndrewNeural") -> Path:
    """Generate a natural neural TTS MP3 file using edge-tts."""
    tmp = Path(tempfile.gettempdir()) / f"omni_tts_{abs(hash((text, voice_name)))}.mp3"
    communicate = edge_tts.Communicate(text[:500], voice=voice_name)
    await communicate.save(str(tmp))
    return tmp


async def speak_text_in_channel(
    channel: discord.VoiceChannel | discord.StageChannel,
    text: str,
    voice_name: str = "en-US-AndrewNeural",
) -> tuple[bool, str]:
    """Synthesize speech and play it inside a Discord voice channel (requires ffmpeg)."""
    if shutil.which("ffmpeg") is None:
        return (
            False,
            "TTS audio generated, but `ffmpeg` isn't installed on this machine yet for live voice-channel playback.",
        )

    mp3_path = await synthesize_tts_mp3(text, voice_name)
    vc = channel.guild.voice_client
    try:
        if vc is None or not isinstance(vc, discord.VoiceClient):
            vc = await channel.connect(timeout=15.0)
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

        if vc.is_playing():
            vc.stop()

        done_event = asyncio.Event()

        def _after(_err: Exception | None) -> None:
            done_event.set()

        vc.play(discord.FFmpegPCMAudio(str(mp3_path)), after=_after)
        await asyncio.wait_for(done_event.wait(), timeout=30.0)
        return True, f"Spoke aloud in <#{channel.id}>."
    except Exception as exc:
        return False, f"Voice playback failed: {exc}"
    finally:
        mp3_path.unlink(missing_ok=True)


async def transcribe_audio_attachment(attachment: discord.Attachment, settings: Settings) -> str | None:
    """Transcribe a Discord voice note (.ogg/.mp3/.wav) via OpenAI Whisper or local faster-whisper."""
    if settings.whisper_mode == "off":
        return None
    audio_bytes = await attachment.read()
    suffix = Path(attachment.filename).suffix or ".ogg"

    if settings.whisper_mode == "openai":
        api_key = settings.openai_api_key.get_secret_value()
        if not api_key:
            return None
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {api_key}"},
                data={"model": "whisper-1"},
                files={"file": (attachment.filename or f"voice{suffix}", audio_bytes, "audio/ogg")},
            )
            if resp.status_code == 200:
                return str(resp.json().get("text", "")).strip() or None
        return None

    if settings.whisper_mode == "local":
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
    """Voice Channel TTS, No-Mic Bridge, Voice Clip Replies, Pomodoro & Voice-Note Transcriber."""

    def __init__(self, bot) -> None:
        self.bot = bot

    @app_commands.command(name="speak", description="Make the bot speak aloud inside your current voice channel.")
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
            cfg = await get_or_create_speech_config(session, interaction.guild.id)
            voice = cfg.tts_voice
        ok, msg = await speak_text_in_channel(target_vc, text, voice)
        await interaction.followup.send(msg if ok else msg, ephemeral=True)

    @app_commands.command(name="voice-clip", description="Generate a spoken voice-clip audio message right in text chat.")
    async def voice_clip_cmd(self, interaction: discord.Interaction, text: str) -> None:
        await interaction.response.defer(thinking=True)
        voice = self.bot.settings.tts_default_voice
        if interaction.guild:
            async with self.bot.db.session() as session:
                voice = (await get_or_create_speech_config(session, interaction.guild.id)).tts_voice
        mp3 = await synthesize_tts_mp3(text, voice)
        try:
            await interaction.followup.send(file=discord.File(str(mp3), filename="omni_voice.mp3"))
        finally:
            mp3.unlink(missing_ok=True)

    @app_commands.command(name="tts-setup", description="Configure the bot's TTS voice, No-Mic VC bridge, and voice-note transcriber.")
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
            cfg = await get_or_create_speech_config(session, interaction.guild.id)
            if voice is not None:
                cfg.tts_voice = voice
            if no_mic_channel is not None:
                cfg.bridge_text_channel_id = no_mic_channel.id
            if auto_transcribe_voice_notes is not None:
                cfg.auto_transcribe_voice_notes = auto_transcribe_voice_notes
        await interaction.response.send_message("Saved speech & TTS settings.", ephemeral=True)

    @app_commands.command(name="leave-vc", description="Disconnect the bot from voice chat.")
    @app_commands.guild_only()
    async def leave_vc_cmd(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        if interaction.guild.voice_client:
            await interaction.guild.voice_client.disconnect(force=True)
            await interaction.response.send_message("Left voice chat.", ephemeral=True)
            return
        await interaction.response.send_message("I'm not in a voice channel.", ephemeral=True)

    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, _after: discord.VoiceState
    ) -> None:
        if member.bot or before.channel is None:
            return
        vc = member.guild.voice_client
        if isinstance(vc, discord.VoiceClient) and vc.channel == before.channel:
            humans_left = [m for m in before.channel.members if not m.bot]
            if not humans_left:
                await vc.disconnect(force=False)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None or not isinstance(message.author, discord.Member):
            return
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, message.guild.id, "speech"):
                return
            cfg = await get_or_create_speech_config(session, message.guild.id)

            # 1. No-Mic VC Bridge
            if (
                cfg.bridge_text_channel_id
                and message.channel.id == cfg.bridge_text_channel_id
                and message.author.voice
                and message.author.voice.channel
                and message.content.strip()
            ):
                await speak_text_in_channel(message.author.voice.channel, message.content.strip(), cfg.tts_voice)

            # 2. Voice-Note (.ogg) Auto-Transcriber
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
                            await message.reply(f"**Voice note transcript:** {transcript[:1800]}", mention_author=False)
                        break


async def setup(bot) -> None:
    await bot.add_cog(SpeechCog(bot))
