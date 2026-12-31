"""Tests for all 72 AI Operator tools, pre-flight validation, execution, and snapshot rollback."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from src.ai.provider import ToolCallRequest
from src.db import DatabaseManager
from src.operator import (
    TOOL_MAP,
    TOOL_SPECS,
    execute_validated_plan,
    export_tool_schemas_for_llm,
    revert_snapshot,
    validate_tool_calls,
)
from src.operator.tools import TOOL_HANDLERS, ExecutionContext


def test_all_72_tools_registered_and_exported() -> None:
    assert len(TOOL_SPECS) == 72
    assert set(TOOL_MAP.keys()) == set(TOOL_HANDLERS.keys())
    schemas = export_tool_schemas_for_llm()
    assert len(schemas) == 72

    # Intent-routed compact export shrinks payload dramatically while preserving exact matching tools
    filtered = export_tool_schemas_for_llm("fix the level system and sync level roles", limit=15)
    assert len(filtered) == 15
    names = {s["name"] for s in filtered}
    assert "fix_level_roles" in names
    assert "set_level_reward" in names


def test_validator_catches_unknown_tools_and_hierarchy_blocks() -> None:
    guild = MagicMock(spec=discord.Guild)
    bot_role = MagicMock(spec=discord.Role)
    bot_role.position = 3
    bot_role.name = "OmniBot"

    high_role = MagicMock(spec=discord.Role)
    high_role.id = 900
    high_role.name = "OwnerRole"
    high_role.position = 10
    high_role.managed = False
    high_role.is_default.return_value = False

    guild.roles = [bot_role, high_role]
    guild.get_role.return_value = high_role

    bot_member = MagicMock(spec=discord.Member)
    bot_member.top_role = bot_role
    bot_member.guild_permissions = discord.Permissions(manage_roles=True, manage_channels=True)

    bad = validate_tool_calls(guild, bot_member, [ToolCallRequest("delete_role", {"role_name_or_id": "OwnerRole"})])
    assert not bad.valid
    assert any("at or above" in e for e in bad.errors)

    good = validate_tool_calls(guild, bot_member, [ToolCallRequest("create_channel", {"name": "vip-chat"})])
    assert good.valid

    # Actor-vs-target hierarchy & admin-grant escalation guard
    actor_role = MagicMock(spec=discord.Role)
    actor_role.position = 4
    actor_role.name = "JrAdmin"
    mid_role = MagicMock(spec=discord.Role)
    mid_role.id = 500
    mid_role.name = "Mod"
    mid_role.position = 5
    mid_role.managed = False
    mid_role.is_default.return_value = False
    low_role = MagicMock(spec=discord.Role)
    low_role.id = 200
    low_role.name = "Member"
    low_role.position = 2
    low_role.managed = False
    low_role.is_default.return_value = False

    bot_role.position = 12
    guild.owner_id = 1
    guild.roles = [bot_role, high_role, mid_role, actor_role, low_role]
    guild.get_role.side_effect = lambda rid: {500: mid_role, 200: low_role, 900: high_role}.get(rid)
    actor = MagicMock(spec=discord.Member)
    actor.id = 55
    actor.top_role = actor_role
    actor.guild_permissions = discord.Permissions(manage_roles=True)

    # Lower trusted_admin cannot edit role at/above their top role or grant Administrator
    esc1 = validate_tool_calls(guild, bot_member, [ToolCallRequest("edit_role", {"role_name_or_id": "Mod"})], actor=actor)
    assert not esc1.valid
    esc2 = validate_tool_calls(
        guild,
        bot_member,
        [ToolCallRequest("edit_role", {"role_name_or_id": "Member", "grant_permissions": ["administrator"]})],
        actor=actor,
    )
    assert not esc2.valid


def test_fuzzy_channel_and_role_resolution_and_command_detection() -> None:
    from src.modules.operator_cog import looks_like_operator_command
    from src.operator.validator import resolve_channel

    guild = MagicMock(spec=discord.Guild)
    cat = MagicMock(spec=discord.CategoryChannel)
    cat.name = "⛩️┃ANIME · MANGA & MEMES"
    ch = MagicMock(spec=discord.TextChannel)
    ch.name = "📜┃rules"
    guild.channels = [cat, ch]
    guild.get_channel.return_value = None

    assert resolve_channel(guild, "rules") is ch
    assert resolve_channel(guild, "anime") is cat
    assert looks_like_operator_command("move #rules to anime category")
    assert not looks_like_operator_command("how is the weather today")
    assert not looks_like_operator_command("you make this server funnier bro")


@pytest.mark.asyncio
async def test_execute_plan_and_undo_snapshot_rollback() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init_models()

    guild = MagicMock(spec=discord.Guild)
    guild.id = 777
    guild.name = "Snap Guild"
    guild.roles = []
    guild.channels = []

    created_ch = MagicMock(spec=discord.TextChannel)
    created_ch.id = 8888
    created_ch.name = "vip-lounge"
    created_ch.delete = AsyncMock()
    guild.create_text_channel = AsyncMock(return_value=created_ch)
    guild.get_channel.side_effect = lambda cid: created_ch if cid == 8888 else None
    guild.get_role.return_value = None

    bot_role = MagicMock(spec=discord.Role)
    bot_role.position = 5
    bot_role.name = "OmniBot"

    bot_member = MagicMock(spec=discord.Member)
    bot_member.id = 999
    bot_member.top_role = bot_role
    bot_member.guild_permissions = discord.Permissions.all()

    actor = MagicMock(spec=discord.Member)
    actor.id = 111
    actor.display_name = "Owner"

    report = validate_tool_calls(guild, bot_member, [ToolCallRequest("create_channel", {"name": "vip-lounge"})])
    assert report.valid

    async with db.session() as session:
        ctx = ExecutionContext(guild=guild, actor=actor, bot_member=bot_member, session=session, bot=MagicMock())
        lines = await execute_validated_plan(ctx, None, "create vip-lounge", report)
        assert lines and "[OK]" in lines[0]

        reverted, msg = await revert_snapshot(session, guild)
        assert reverted
        assert "1 Discord changes" in msg
        created_ch.delete.assert_awaited_once()

    await db.close()
