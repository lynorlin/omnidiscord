"""Speech, Solo Engagement, Retention & System Self-Repair tool handlers (14 tools)."""

from __future__ import annotations

import discord
from sqlalchemy import select

from src.db.models import LevelReward, MemberLevel
from src.db.repository import (
    apply_feature_preset,
    get_or_create_level_config,
    get_or_create_speech_config,
    set_module_enabled,
)
from src.operator.schemas import (
    ApplyFeaturePresetArgs,
    ConfigureDeadChatReviverArgs,
    ConfigurePomodoroVCArgs,
    ConfigureQuestsAndRPGArgs,
    ConfigureTTSBridgeArgs,
    ConfigureVoiceNoteTranscriberArgs,
    FixLevelRolesArgs,
    RecalculateLevelsArgs,
    SetLevelRewardArgs,
    SpawnMysteryCrateArgs,
    SpeakInVCArgs,
    ToggleFeatureModuleArgs,
    UndoSnapshotArgs,
    UpdateLevelConfigArgs,
)
from src.operator.snapshot import revert_snapshot
from src.operator.tools.common import ExecutionContext, ToolHandler, ToolResult
from src.operator.validator import resolve_channel, resolve_role
from src.utils.permissions import can_bot_manage_role


def compute_level_from_xp(total_xp: int, base: int = 50, linear: int = 100, offset: int = 100) -> int:
    """Compute level given cumulative XP using quadratic curve."""
    level = 0
    remaining = max(0, total_xp)
    while True:
        needed = max(50, base * (level**2) + linear * level + offset)
        if remaining < needed:
            break
        remaining -= needed
        level += 1
        if level >= 500:
            break
    return level


def xp_needed_for_next_level(level: int, base: int = 50, linear: int = 100, offset: int = 100) -> int:
    return max(50, base * (level**2) + linear * level + offset)


async def sync_member_level_roles(
    guild: discord.Guild,
    bot_member: discord.Member,
    member: discord.Member,
    level: int,
    rewards: list[LevelReward],
    stack_roles: bool,
    remove_unearned: bool = False,
) -> int:
    """Sync a single member's level reward roles safely; returns count of role changes."""
    earned_roles: list[discord.Role] = []
    all_reward_roles: list[discord.Role] = []
    for rw in sorted(rewards, key=lambda r: r.level_required):
        role = guild.get_role(rw.role_id)
        if role is None:
            continue
        ok, _ = can_bot_manage_role(bot_member, role)
        if not ok:
            continue
        all_reward_roles.append(role)
        if level >= rw.level_required:
            earned_roles.append(role)

    expected = set(earned_roles) if stack_roles else ({earned_roles[-1]} if earned_roles else set())
    current = set(member.roles)
    changes = 0
    to_add = [r for r in expected if r not in current]
    if to_add:
        await member.add_roles(*to_add, reason="Level role reward sync")
        changes += len(to_add)
    if remove_unearned or not stack_roles:
        to_remove = [r for r in all_reward_roles if r in current and r not in expected]
        if to_remove:
            await member.remove_roles(*to_remove, reason="Level role reward sync")
            changes += len(to_remove)
    return changes


async def handle_speak_in_vc(ctx: ExecutionContext, args: SpeakInVCArgs) -> ToolResult:
    vc: discord.VoiceChannel | discord.StageChannel | None = None
    if args.voice_channel_name_or_id:
        ch = resolve_channel(ctx.guild, args.voice_channel_name_or_id)
        if isinstance(ch, (discord.VoiceChannel, discord.StageChannel)):
            vc = ch
    elif ctx.actor.voice and ctx.actor.voice.channel:
        vc = ctx.actor.voice.channel

    if vc is None:
        return ToolResult(False, "Join a voice channel or specify which voice channel to speak in.")

    from src.modules.speech import speak_text_in_channel

    speech_cfg = await get_or_create_speech_config(ctx.session, ctx.guild.id)
    ok, msg = await speak_text_in_channel(vc, args.text, args.voice_name or speech_cfg.tts_voice)
    return ToolResult(ok, msg)


async def handle_configure_tts_bridge(ctx: ExecutionContext, args: ConfigureTTSBridgeArgs) -> ToolResult:
    cfg = await get_or_create_speech_config(ctx.session, ctx.guild.id)
    cfg.tts_voice = args.voice_name
    if args.bridge_text_channel_name_or_id:
        ch = resolve_channel(ctx.guild, args.bridge_text_channel_name_or_id)
        if ch is not None:
            cfg.bridge_text_channel_id = ch.id
    await ctx.session.flush()
    return ToolResult(True, f"Updated VC TTS voice (`{cfg.tts_voice}`) and bridge channel.")


async def handle_configure_voice_note_transcriber(
    ctx: ExecutionContext, args: ConfigureVoiceNoteTranscriberArgs
) -> ToolResult:
    cfg = await get_or_create_speech_config(ctx.session, ctx.guild.id)
    cfg.auto_transcribe_voice_notes = args.enabled
    await ctx.session.flush()
    return ToolResult(True, f"Voice-note auto-transcriber is now `{'ON' if args.enabled else 'OFF'}`.")


async def handle_configure_dead_chat_reviver(ctx: ExecutionContext, args: ConfigureDeadChatReviverArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if ch is None:
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found.")
    await set_module_enabled(
        ctx.session,
        ctx.guild.id,
        "workflows",
        True,
        {"dead_chat_channel_id": ch.id, "dead_chat_idle_minutes": args.idle_minutes, "dead_chat_enabled": args.enabled},
    )
    return ToolResult(True, f"Dead-chat reviver on <#{ch.id}> set to `{args.enabled}` ({args.idle_minutes}m idle).")


async def handle_configure_quests_and_rpg(ctx: ExecutionContext, args: ConfigureQuestsAndRPGArgs) -> ToolResult:
    await set_module_enabled(
        ctx.session,
        ctx.guild.id,
        "economy_rpg",
        args.enabled,
        {"quest_coin_bonus": args.quest_coin_bonus},
    )
    return ToolResult(True, f"Quests & Idle RPG set to `{'ON' if args.enabled else 'OFF'}`.")


async def handle_spawn_mystery_crate(ctx: ExecutionContext, args: SpawnMysteryCrateArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if not isinstance(ch, discord.TextChannel):
        return ToolResult(False, f"Text channel `{args.channel_name_or_id}` not found.")
    from src.modules.economy_rpg import MysteryCrateView

    view = MysteryCrateView(coin_reward=args.coin_reward, xp_reward=args.xp_reward, session_maker=ctx.bot.db.session)
    await ch.send(
        f"**Mystery Supply Crate Dropped!** First person to grab it gets `{args.coin_reward}` coins + `{args.xp_reward}` XP.",
        view=view,
    )
    return ToolResult(True, f"Dropped a mystery crate in <#{ch.id}>.")


async def handle_configure_pomodoro_vc(ctx: ExecutionContext, args: ConfigurePomodoroVCArgs) -> ToolResult:
    vc = resolve_channel(ctx.guild, args.voice_channel_name_or_id)
    if not isinstance(vc, discord.VoiceChannel):
        return ToolResult(False, f"Voice channel `{args.voice_channel_name_or_id}` not found.")
    cfg = await get_or_create_speech_config(ctx.session, ctx.guild.id)
    cfg.pomodoro_channel_id = vc.id
    await ctx.session.flush()
    return ToolResult(
        True,
        f"Configured Pomodoro voice channel <#{vc.id}> ({args.focus_minutes}m focus / {args.break_minutes}m break).",
    )


async def handle_toggle_feature_module(ctx: ExecutionContext, args: ToggleFeatureModuleArgs) -> ToolResult:
    try:
        await set_module_enabled(ctx.session, ctx.guild.id, args.module_name, args.enabled)
    except ValueError as exc:
        return ToolResult(False, str(exc))
    return ToolResult(True, f"Module `{args.module_name}` is now `{'ON' if args.enabled else 'OFF'}`.")


async def handle_apply_feature_preset(ctx: ExecutionContext, args: ApplyFeaturePresetArgs) -> ToolResult:
    state = await apply_feature_preset(ctx.session, ctx.guild.id, args.preset_name)
    on_count = sum(1 for v in state.values() if v)
    return ToolResult(True, f"Applied preset `{args.preset_name}` ({on_count}/{len(state)} modules active).")


async def handle_update_level_config(ctx: ExecutionContext, args: UpdateLevelConfigArgs) -> ToolResult:
    cfg = await get_or_create_level_config(ctx.session, ctx.guild.id)
    if args.xp_min is not None:
        cfg.xp_min = args.xp_min
    if args.xp_max is not None:
        cfg.xp_max = max(cfg.xp_min, args.xp_max)
    if args.cooldown_sec is not None:
        cfg.cooldown_sec = args.cooldown_sec
    if args.voice_xp_per_min is not None:
        cfg.voice_xp_per_min = args.voice_xp_per_min
    if args.stack_roles is not None:
        cfg.stack_roles = args.stack_roles
    if args.global_multiplier is not None:
        cfg.global_multiplier = args.global_multiplier
    if args.announce_channel_name_or_id is not None:
        ch = resolve_channel(ctx.guild, args.announce_channel_name_or_id)
        if ch is not None:
            cfg.announce_channel_id = ch.id
    await ctx.session.flush()
    return ToolResult(
        True,
        f"Updated level config (xp={cfg.xp_min}-{cfg.xp_max}, cooldown={cfg.cooldown_sec}s, voice={cfg.voice_xp_per_min}/m).",
    )


async def handle_set_level_reward(ctx: ExecutionContext, args: SetLevelRewardArgs) -> ToolResult:
    role = resolve_role(ctx.guild, args.role_name_or_id)
    if role is None:
        return ToolResult(False, f"Role `{args.role_name_or_id}` not found.")
    ok, msg = can_bot_manage_role(ctx.bot_member, role)
    if not ok:
        return ToolResult(False, msg)

    stmt = select(LevelReward).where(
        LevelReward.guild_id == ctx.guild.id,
        LevelReward.level_required == args.level_required,
    )
    existing = (await ctx.session.execute(stmt)).scalar_one_or_none()
    if existing is None:
        ctx.session.add(
            LevelReward(guild_id=ctx.guild.id, level_required=args.level_required, role_id=role.id)
        )
    else:
        existing.role_id = role.id
    await ctx.session.flush()
    return ToolResult(True, f"Set Level {args.level_required} reward -> `@{role.name}`.")


async def handle_fix_level_roles(ctx: ExecutionContext, args: FixLevelRolesArgs) -> ToolResult:
    cfg = await get_or_create_level_config(ctx.session, ctx.guild.id)
    rw_stmt = select(LevelReward).where(LevelReward.guild_id == ctx.guild.id)
    rewards = list((await ctx.session.execute(rw_stmt)).scalars().all())
    if not rewards:
        return ToolResult(True, "No level reward roles configured yet.")

    m_stmt = select(MemberLevel).where(MemberLevel.guild_id == ctx.guild.id)
    rows = (await ctx.session.execute(m_stmt)).scalars().all()
    fixed_members = 0
    total_changes = 0
    for row in rows:
        member = ctx.guild.get_member(row.user_id)
        if member is None or member.bot:
            continue
        changed = await sync_member_level_roles(
            ctx.guild,
            ctx.bot_member,
            member,
            row.level,
            rewards,
            cfg.stack_roles,
            remove_unearned=args.remove_unearned,
        )
        if changed > 0:
            fixed_members += 1
            total_changes += changed
    return ToolResult(True, f"Synced level roles for {fixed_members} member(s) ({total_changes} role updates).")


async def handle_recalculate_all_levels(ctx: ExecutionContext, args: RecalculateLevelsArgs) -> ToolResult:
    cfg = await get_or_create_level_config(ctx.session, ctx.guild.id)
    m_stmt = select(MemberLevel).where(MemberLevel.guild_id == ctx.guild.id)
    rows = (await ctx.session.execute(m_stmt)).scalars().all()
    updated = 0
    for row in rows:
        new_lvl = compute_level_from_xp(row.total_xp, cfg.formula_base, cfg.formula_linear, cfg.formula_offset)
        if new_lvl != row.level:
            row.level = new_lvl
            updated += 1
    await ctx.session.flush()
    extra = ""
    if args.sync_roles_after:
        sync_res = await handle_fix_level_roles(ctx, FixLevelRolesArgs(remove_unearned=True))
        extra = f" {sync_res.message}"
    return ToolResult(True, f"Recalculated {len(rows)} member(s) ({updated} level changes).{extra}")


async def handle_undo_last_snapshot(ctx: ExecutionContext, args: UndoSnapshotArgs) -> ToolResult:
    ok, msg = await revert_snapshot(ctx.session, ctx.guild, args.snapshot_id)
    return ToolResult(ok, msg)


SPEECH_AND_SYSTEM_HANDLERS: dict[str, ToolHandler] = {
    "speak_in_vc": handle_speak_in_vc,  # type: ignore[dict-item]
    "configure_tts_bridge": handle_configure_tts_bridge,  # type: ignore[dict-item]
    "configure_voice_note_transcriber": handle_configure_voice_note_transcriber,  # type: ignore[dict-item]
    "configure_dead_chat_reviver": handle_configure_dead_chat_reviver,  # type: ignore[dict-item]
    "configure_quests_and_rpg": handle_configure_quests_and_rpg,  # type: ignore[dict-item]
    "spawn_mystery_crate": handle_spawn_mystery_crate,  # type: ignore[dict-item]
    "configure_pomodoro_vc": handle_configure_pomodoro_vc,  # type: ignore[dict-item]
    "toggle_feature_module": handle_toggle_feature_module,  # type: ignore[dict-item]
    "apply_feature_preset": handle_apply_feature_preset,  # type: ignore[dict-item]
    "update_level_config": handle_update_level_config,  # type: ignore[dict-item]
    "set_level_reward": handle_set_level_reward,  # type: ignore[dict-item]
    "fix_level_roles": handle_fix_level_roles,  # type: ignore[dict-item]
    "recalculate_all_levels": handle_recalculate_all_levels,  # type: ignore[dict-item]
    "undo_last_snapshot": handle_undo_last_snapshot,  # type: ignore[dict-item]
}
