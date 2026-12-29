"""Module #12: Temporary Voice Channels ('Join to Create') with Owner Control Buttons."""

from __future__ import annotations

import contextlib

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import select

from src.db.models import GuildModule, TempVoiceChannel
from src.db.repository import is_module_enabled, set_module_enabled


class RenameVCModal(discord.ui.Modal, title="Rename Your Voice Channel"):
    new_name = discord.ui.TextInput(label="Channel Name", max_length=64)

    def __init__(self, channel: discord.VoiceChannel) -> None:
        super().__init__()
        self.channel = channel

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.channel.edit(name=str(self.new_name))
        await interaction.response.send_message(f"Renamed VC to **{self.new_name}**.", ephemeral=True)


class TempVoiceControlsView(discord.ui.View):
    def __init__(self, owner_id: int, channel_id: int) -> None:
        super().__init__(timeout=None)
        self.owner_id = owner_id
        self.channel_id = channel_id

    def _is_owner(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id

    @discord.ui.button(label="Lock / Unlock", style=discord.ButtonStyle.secondary, custom_id="tvc_lock")
    async def lock_toggle(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if not self._is_owner(interaction) or interaction.guild is None:
            await interaction.response.send_message("Only the VC owner can use this.", ephemeral=True)
            return
        ch = interaction.guild.get_channel(self.channel_id)
        if not isinstance(ch, discord.VoiceChannel):
            return
        ow = ch.overwrites_for(interaction.guild.default_role)
        locked = ow.connect is False
        ow.connect = None if locked else False
        await ch.set_permissions(interaction.guild.default_role, overwrite=ow)
        await interaction.response.send_message("Unlocked VC." if locked else "Locked VC.", ephemeral=True)

    @discord.ui.button(label="Rename", style=discord.ButtonStyle.primary, custom_id="tvc_rename")
    async def rename(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if not self._is_owner(interaction) or interaction.guild is None:
            await interaction.response.send_message("Only the VC owner can rename it.", ephemeral=True)
            return
        ch = interaction.guild.get_channel(self.channel_id)
        if isinstance(ch, discord.VoiceChannel):
            await interaction.response.send_modal(RenameVCModal(ch))

    @discord.ui.button(label="Limit 5", style=discord.ButtonStyle.secondary, custom_id="tvc_limit5")
    async def limit5(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if not self._is_owner(interaction) or interaction.guild is None:
            await interaction.response.send_message("Only the VC owner can change user limits.", ephemeral=True)
            return
        ch = interaction.guild.get_channel(self.channel_id)
        if isinstance(ch, discord.VoiceChannel):
            new_limit = 0 if ch.user_limit == 5 else 5
            await ch.edit(user_limit=new_limit)
            await interaction.response.send_message(f"VC user limit set to `{new_limit or 'unlimited'}`.", ephemeral=True)


class TempVoiceCog(commands.Cog):
    """Join-to-Create temporary voice channels with automatic empty cleanup."""

    def __init__(self, bot) -> None:
        self.bot = bot

    @app_commands.command(name="tempvoice-setup", description="Set a 'Join to Create' voice lobby channel.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    @app_commands.checks.has_permissions(manage_channels=True)
    async def tempvoice_setup(self, interaction: discord.Interaction, lobby_channel: discord.VoiceChannel) -> None:
        assert interaction.guild is not None
        await interaction.response.defer(ephemeral=True)
        async with self.bot.db.session() as session:
            await set_module_enabled(
                session, interaction.guild.id, "temp_voice", True, {"lobby_channel_id": lobby_channel.id}
            )
        await interaction.followup.send(
            f"Join-to-Create lobby set to <#{lobby_channel.id}>. Joining it will spawn a personal VC!",
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        if member.bot:
            return
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, member.guild.id, "temp_voice"):
                return
            mod_row = await session.get(GuildModule, (member.guild.id, "temp_voice"))
            lobby_id = None
            if mod_row:
                import json
                lobby_id = json.loads(mod_row.config_json or "{}").get("lobby_channel_id")

            # Spawn personal VC when joining lobby
            if after.channel and lobby_id and after.channel.id == int(lobby_id):
                new_vc = await member.guild.create_voice_channel(
                    name=f"{member.display_name[:20]}'s VC",
                    category=after.channel.category,
                    reason="Temp Voice Join-to-Create",
                )
                session.add(
                    TempVoiceChannel(
                        channel_id=new_vc.id,
                        guild_id=member.guild.id,
                        owner_id=member.id,
                        lobby_channel_id=after.channel.id,
                    )
                )
                await member.move_to(new_vc)
                await new_vc.send(
                    f"{member.mention} — your private voice controls:",
                    view=TempVoiceControlsView(member.id, new_vc.id),
                )

            # Cleanup empty temp VCs
            if before.channel is not None and len(before.channel.members) == 0:
                tvc = (
                    await session.execute(select(TempVoiceChannel).where(TempVoiceChannel.channel_id == before.channel.id))
                ).scalar_one_or_none()
                if tvc is not None:
                    await session.delete(tvc)
                    with contextlib.suppress(discord.HTTPException):
                        await before.channel.delete(reason="Empty temp VC cleanup")


async def setup(bot) -> None:
    await bot.add_cog(TempVoiceCog(bot))
