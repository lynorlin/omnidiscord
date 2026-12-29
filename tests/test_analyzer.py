"""Read-only Analyzer & Educational /learn tests."""

from __future__ import annotations

from unittest.mock import MagicMock

import discord
from src.analyzer import audit_server, diagnose_leveling, inspect_bot_runtime, render_learn_topic
from src.db.models import LevelConfig, LevelReward, MemberLevel


def _mock_guild() -> MagicMock:
    guild = MagicMock(spec=discord.Guild)
    guild.id = 100
    guild.name = "Test Guild"
    guild.member_count = 3
    guild.owner_id = 1

    everyone = MagicMock(spec=discord.Role)
    everyone.id = 100
    everyone.name = "@everyone"
    everyone.position = 0
    everyone.is_default.return_value = True
    everyone.managed = False
    everyone.permissions = discord.Permissions(send_messages=True, mention_everyone=False, use_external_apps=True)
    everyone.members = []

    admin_role = MagicMock(spec=discord.Role)
    admin_role.id = 200
    admin_role.name = "Admin"
    admin_role.position = 5
    admin_role.is_default.return_value = False
    admin_role.managed = False
    admin_role.permissions = discord.Permissions(administrator=True)
    admin_role.members = [MagicMock()]

    bot_role = MagicMock(spec=discord.Role)
    bot_role.id = 300
    bot_role.name = "OmniBot"
    bot_role.position = 3
    bot_role.is_default.return_value = False
    bot_role.managed = True
    bot_role.permissions = discord.Permissions(manage_roles=True, manage_channels=True)
    bot_role.members = [MagicMock()]

    lvl10_role = MagicMock(spec=discord.Role)
    lvl10_role.id = 400
    lvl10_role.name = "Level 10"
    lvl10_role.position = 2
    lvl10_role.is_default.return_value = False
    lvl10_role.managed = False
    lvl10_role.permissions = discord.Permissions.none()
    lvl10_role.members = []

    guild.default_role = everyone
    guild.roles = [everyone, lvl10_role, bot_role, admin_role]

    def _get_role(rid: int):
        return next((r for r in guild.roles if r.id == rid), None)

    guild.get_role.side_effect = _get_role

    ch = MagicMock(spec=discord.TextChannel)
    ch.name = "general"
    ch.category_id = None
    ow = discord.PermissionOverwrite(mention_everyone=True)
    ch.overwrites_for.return_value = ow
    guild.channels = [ch]

    bot_member = MagicMock(spec=discord.Member)
    bot_member.id = 999
    bot_member.bot = True
    bot_member.display_name = "OmniBot"
    bot_member.name = "omnibot"
    bot_member.top_role = bot_role
    bot_member.guild_permissions = discord.Permissions(manage_roles=True, manage_channels=True)

    user1 = MagicMock(spec=discord.Member)
    user1.id = 501
    user1.bot = False
    user1.display_name = "Alice"
    user1.roles = [everyone]

    guild.members = [bot_member, user1]
    guild.get_member.side_effect = lambda uid: user1 if uid == 501 else (bot_member if uid == 999 else None)
    guild.me = bot_member
    return guild


def test_server_auditor_flags_everyone_leak_and_powerful_roles() -> None:
    guild = _mock_guild()
    report = audit_server(guild)
    assert any("UseExternalApps" in r for r in report.everyone_risks)
    assert any("MentionEveryone" in r for r in report.everyone_risks)
    assert any("Admin" in line for line in report.powerful_roles)
    assert "#general" in report.uncategorized_channels


def test_bot_inspector_and_learn_topics() -> None:
    guild = _mock_guild()
    intents = discord.Intents.default()
    intents.members = True
    intents.message_content = True
    rep = inspect_bot_runtime(guild, guild.me, intents, 0.042, commands_count=50)
    assert rep.latency_ms == 42
    assert any("Admin" in r for r in rep.roles_above_bot)
    guide = render_learn_topic("permissions-and-hierarchy", guild, guild.me)
    assert "OmniBot" in guide


def test_leveling_diagnostic_catches_desync_and_hierarchy_issues() -> None:
    guild = _mock_guild()
    cfg = LevelConfig(guild_id=100, cooldown_sec=0, xp_min=15, xp_max=25, stack_roles=True)
    rewards = [
        LevelReward(guild_id=100, level_required=10, role_id=400),
        LevelReward(guild_id=100, level_required=20, role_id=200),  # Above bot!
    ]
    members = [MemberLevel(guild_id=100, user_id=501, total_xp=50000, level=12)]
    diag = diagnose_leveling(guild, guild.me, True, cfg, rewards, members)
    assert any("cooldown_sec" in w for w in diag.config_warnings)
    assert any("Admin" in i for i in diag.reward_issues)
    assert diag.desynced_members_count == 1
