"""Authorization gates for AI Operator (/do) and conversational AI chat."""

from __future__ import annotations

import json
from dataclasses import dataclass

from src.config import Settings
from src.db.models import GuildSettings


@dataclass(slots=True)
class AuthContext:
    user_id: int
    guild_id: int | None
    guild_owner_id: int | None
    role_ids: set[int]
    channel_id: int | None
    is_dm: bool
    has_manage_guild: bool = False
    has_administrator: bool = False


def _parse_json_int_set(raw: str | None) -> set[int]:
    if not raw:
        return set()
    try:
        items = json.loads(raw)
        return {int(x) for x in items}
    except (ValueError, TypeError):
        return set()


def is_operator_authorized(
    auth: AuthContext,
    settings: Settings,
    guild_cfg: GuildSettings | None = None,
) -> tuple[bool, str]:
    """Check whether a user may run server-mutating /do operator plans."""
    if auth.is_dm or auth.guild_id is None:
        return False, "Server operator commands can't run in DMs — use them inside your server."

    if auth.user_id in settings.owner_id_set:
        return True, "bot_owner"

    if auth.guild_owner_id is not None and auth.user_id == auth.guild_owner_id:
        return True, "guild_owner"

    if auth.has_administrator:
        return True, "guild_administrator"

    if guild_cfg is not None:
        trusted_roles = _parse_json_int_set(guild_cfg.trusted_admin_role_ids_json)
        if auth.role_ids & trusted_roles:
            return True, "trusted_admin_role"

    return (
        False,
        "Only the server owner, admins with Administrator power, bot owner, or a whitelisted trusted-admin role can run this command.",
    )


def is_public_ai_authorized(
    auth: AuthContext,
    settings: Settings,
    guild_cfg: GuildSettings | None = None,
) -> tuple[bool, str]:
    """Check whether a user may talk to the conversational AI in this context."""
    if auth.is_dm:
        if auth.user_id in settings.owner_id_set and settings.ai_allow_dms:
            return True, "owner_dm"
        return False, "AI chat is turned off in DMs to keep server budgets safe."

    op_ok, op_reason = is_operator_authorized(auth, settings, guild_cfg)
    if op_ok:
        return True, op_reason

    mode = guild_cfg.ai_access_mode if guild_cfg else settings.ai_access_mode
    if mode == "all_members":
        return True, "all_members"

    if mode == "owner_only":
        return False, "AI chat is currently set to owner/admin-only mode."

    if guild_cfg is not None:
        trusted_ai_roles = _parse_json_int_set(guild_cfg.trusted_ai_role_ids_json)
        if auth.role_ids & trusted_ai_roles:
            return True, "trusted_ai_role"

    if mode == "trusted_roles":
        return False, "AI chat is restricted to trusted server roles."

    if mode == "channel_scoped":
        allowed_channels = set(settings.allowed_ai_channel_set)
        if guild_cfg is not None:
            allowed_channels |= _parse_json_int_set(guild_cfg.ai_allowed_channel_ids_json)
        if auth.channel_id is not None and auth.channel_id in allowed_channels:
            return True, "channel_scoped"
        return False, "You can only chat with me in the approved AI channels."

    return False, "AI chat is disabled."
