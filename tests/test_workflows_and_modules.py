"""Tests for workflows (14 templates), leveling repair, games, PNG cards, presets & dashboard."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from fastapi.testclient import TestClient
from src.config import Settings
from src.dashboard import create_dashboard_app
from src.db import DatabaseManager
from src.db.models import EconomyAccount, LevelReward, ServerWorkflow
from src.db.repository import ALL_MODULES, FEATURE_PRESETS, apply_feature_preset, get_module_states
from src.modules.games import Game2048View, score_wordle_guess
from src.operator.tools.systems import compute_level_from_xp, sync_member_level_roles
from src.utils.card_renderer import render_banner_card, render_rank_card
from src.workflows import WORKFLOW_TEMPLATES, WorkflowContext, WorkflowEngine


def test_feature_presets_cover_all_27_modules() -> None:
    assert len(ALL_MODULES) == 27
    assert FEATURE_PRESETS["full_suite"] == set(ALL_MODULES)
    assert len(WORKFLOW_TEMPLATES) == 14


def test_wordle_and_2048_and_png_rendering() -> None:
    assert score_wordle_guess("crane", "crane") == "🟩🟩🟩🟩🟩"
    assert score_wordle_guess("enarc", "crane") == "🟨🟨🟩🟨🟨"

    row, gained = Game2048View._slide_row_left([2, 2, 4, 0])
    assert row == [4, 4, 0, 0]
    assert gained == 4

    rank_png = render_rank_card("Johan", 12, 1, 350, 1000, 15200)
    assert rank_png.startswith(b"\x89PNG")
    banner_png = render_banner_card("Welcome Johan!", "Member #42", "OmniDiscord")
    assert banner_png.startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_workflow_engine_triggers_conditions_and_actions() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init_models()

    guild = MagicMock(spec=discord.Guild)
    guild.id = 55
    guild.name = "Workflow Guild"
    ch = MagicMock(spec=discord.TextChannel)
    ch.id = 10
    ch.name = "general"
    ch.send = AsyncMock()

    member = MagicMock(spec=discord.Member)
    member.id = 22
    member.display_name = "NewGuy"
    member.mention = "<@22>"
    member.created_at = datetime.now(UTC) - timedelta(days=1)  # < 3 days old alt!

    bot = MagicMock()
    bot.db = db
    engine = WorkflowEngine(bot)

    async with db.session() as session:
        session.add(
            ServerWorkflow(
                guild_id=55,
                name="New Alt Bonus",
                trigger_type="member_join",
                conditions_json='[{"type":"account_age_days","lt":3}]',
                actions_json='[{"type":"award_coins","amount":75},{"type":"send_message","text":"Hi {mention}"}]',
                cooldown_sec=0,
                enabled=True,
            )
        )
        await session.flush()

        ran = await engine.dispatch(
            session,
            WorkflowContext(guild=guild, trigger_type="member_join", member=member, channel=ch),
        )
        assert ran == 1
        acc = await session.get(EconomyAccount, (55, 22))
        assert acc is not None and acc.wallet == 75
        ch.send.assert_awaited_once()

    await db.close()


@pytest.mark.asyncio
async def test_level_math_and_role_sync() -> None:
    lvl = compute_level_from_xp(5000)
    assert lvl >= 4

    guild = MagicMock(spec=discord.Guild)
    bot_role = MagicMock(spec=discord.Role)
    bot_role.position = 10
    bot_role.name = "Bot"

    lvl5_role = MagicMock(spec=discord.Role)
    lvl5_role.id = 505
    lvl5_role.name = "Level 5"
    lvl5_role.position = 2
    lvl5_role.managed = False
    lvl5_role.is_default.return_value = False

    guild.get_role.side_effect = lambda rid: lvl5_role if rid == 505 else None
    bot_member = MagicMock(spec=discord.Member)
    bot_member.top_role = bot_role
    bot_member.guild_permissions = discord.Permissions(manage_roles=True)

    member = MagicMock(spec=discord.Member)
    member.roles = []
    member.add_roles = AsyncMock()
    member.remove_roles = AsyncMock()

    changes = await sync_member_level_roles(
        guild,
        bot_member,
        member,
        level=6,
        rewards=[LevelReward(guild_id=1, level_required=5, role_id=505)],
        stack_roles=True,
    )
    assert changes == 1
    member.add_roles.assert_awaited_once()


@pytest.mark.asyncio
async def test_dashboard_api_auth_and_presets() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init_models()
    settings = Settings(dashboard_admin_token="super-secure-local-admin-token-12345")
    app = create_dashboard_app(settings, db)

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/guilds/1/modules").status_code == 401
        res = client.post(
            "/api/guilds/1/presets",
            headers={"X-Admin-Token": "super-secure-local-admin-token-12345"},
            json={"preset_name": "gaming_community"},
        )
        assert res.status_code == 200
        assert res.json()["modules"]["games"] is True
        assert res.json()["modules"]["tickets"] is False

    async with db.session() as session:
        await apply_feature_preset(session, 2, "full_suite")
        states = await get_module_states(session, 2)
        assert all(states.values())

    await db.close()


@pytest.mark.asyncio
async def test_all_15_cogs_load_cleanly() -> None:
    from src.bot import COG_EXTENSIONS, OmniDiscordBot
    from src.main import compute_least_privilege_permissions, generate_invite_url

    settings = Settings(database_url="sqlite+aiosqlite:///:memory:")
    bot = OmniDiscordBot(settings)
    await bot.db.init_models()
    for ext in COG_EXTENSIONS:
        await bot.load_extension(ext)
    assert len(bot.cogs) == len(COG_EXTENSIONS)
    assert len(bot.tree.get_commands()) >= 40
    safe_perm = compute_least_privilege_permissions()
    assert not discord.Permissions(safe_perm).administrator
    assert f"permissions={safe_perm}" in generate_invite_url("12345", least_privilege=True)
    await bot.close()
