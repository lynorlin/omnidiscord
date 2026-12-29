"""Main Discord Bot class assembling all Cogs, DB, AI, Persona, Security & Workflows."""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from src.ai import create_ai_provider
from src.config import Settings
from src.db import DatabaseManager
from src.security import BudgetLimiter, SecretScrubber
from src.utils import setup_logging
from src.workflows import WorkflowEngine

COG_EXTENSIONS: tuple[str, ...] = (
    "src.modules.analyzer_cog",
    "src.modules.operator_cog",
    "src.modules.features_cog",
    "src.modules.leveling",
    "src.modules.economy_rpg",
    "src.modules.moderation",
    "src.modules.audit_logs",
    "src.modules.tickets",
    "src.modules.roles",
    "src.modules.welcome",
    "src.modules.temp_voice",
    "src.modules.community_tools",
    "src.modules.engagement",
    "src.modules.games",
    "src.modules.speech",
)


def build_bot_intents() -> discord.Intents:
    intents = discord.Intents.default()
    intents.members = True
    intents.message_content = True
    intents.voice_states = True
    intents.moderation = True
    intents.auto_moderation = True
    return intents


class OmniDiscordBot(commands.Bot):
    """All-in-one open-source AI Server Operator & Community Bot."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned_or(settings.default_prefix),
            intents=build_bot_intents(),
            help_command=None,
        )
        self.settings = settings
        self.scrubber = SecretScrubber(settings.loaded_secrets())
        self.log: logging.Logger = setup_logging(self.scrubber)
        self.db = DatabaseManager(settings.database_url)
        self.ai_provider = create_ai_provider(settings)
        self.budget_limiter = BudgetLimiter(settings)
        self.workflows = WorkflowEngine(self)
        self.tree.on_error = self.on_app_command_error

    async def on_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        """Human-friendly global error handler preventing silent 'application did not respond' failures."""
        orig = getattr(error, "original", error)
        if isinstance(error, app_commands.MissingPermissions):
            perms = ", ".join(error.missing_permissions)
            msg = f"You need `{perms}` permission in this server to run that."
        elif isinstance(error, app_commands.NoPrivateMessage):
            msg = "Run that command inside a Discord server channel."
        elif isinstance(error, app_commands.CheckFailure):
            msg = "You don't have permission to use that command here."
        elif isinstance(error, app_commands.BotMissingPermissions):
            perms = ", ".join(error.missing_permissions)
            msg = f"I'm missing `{perms}` permission — grant that to my role in Server Settings and try again."
        elif isinstance(error, app_commands.CommandOnCooldown):
            msg = f"Give it `{error.retry_after:.1f}s` before running that again."
        elif isinstance(orig, discord.Forbidden):
            msg = (
                "Discord blocked that action (`403 Forbidden`). Check that my role sits **above** the target role "
                "and has the needed permissions (run `/analyze bot` to inspect)."
            )
        else:
            safe = self.scrubber.scrub(str(orig))
            self.log.exception("Slash command error: %s", safe)
            msg = f"Something tripped up while running that: `{safe[:300]}`"

        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except discord.HTTPException:
            pass

    async def setup_hook(self) -> None:
        self.settings.ensure_runtime_dirs()
        await self.db.init_models()
        for ext in COG_EXTENSIONS:
            await self.load_extension(ext)
            self.log.info("Loaded cog: %s", ext)
        await self.tree.sync()
        self.log.info("Synced %d application commands.", len(self.tree.get_commands()))

    async def close(self) -> None:
        await self.db.close()
        await super().close()
