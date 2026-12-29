"""Moderation, Purge & Guild Settings / AutoMod / Event tool handlers (14 tools)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import discord
from sqlalchemy import func, select

from src.db.models import ModCase
from src.db.repository import get_or_create_guild
from src.operator.schemas import (
    CreateAutomodRuleArgs,
    CreateScheduledEventArgs,
    DeleteAutomodRuleArgs,
    EditAutomodRuleArgs,
    EditBotGuildProfileArgs,
    EditServerSettingsArgs,
    KickOrBanArgs,
    ManageWebhookOrInviteArgs,
    PurgeMessagesArgs,
    TimeoutMemberArgs,
    ToggleServerLockdownArgs,
    UnbanMemberArgs,
    WarnMemberArgs,
)
from src.operator.tools.common import ExecutionContext, ToolHandler, ToolResult
from src.operator.validator import resolve_channel, resolve_member
from src.utils.permissions import can_bot_moderate_member


async def _log_mod_case(
    ctx: ExecutionContext,
    action: str,
    target_id: int,
    reason: str,
    duration_sec: int | None = None,
) -> int:
    stmt = select(func.coalesce(func.max(ModCase.case_number), 0)).where(ModCase.guild_id == ctx.guild.id)
    next_num = int((await ctx.session.execute(stmt)).scalar_one() or 0) + 1
    ctx.session.add(
        ModCase(
            guild_id=ctx.guild.id,
            case_number=next_num,
            action=action,
            target_user_id=target_id,
            moderator_user_id=ctx.actor.id,
            reason=reason,
            duration_sec=duration_sec,
        )
    )
    await ctx.session.flush()
    return next_num


async def handle_warn_member(ctx: ExecutionContext, args: WarnMemberArgs) -> ToolResult:
    member = resolve_member(ctx.guild, args.user_id_or_name)
    if member is None:
        return ToolResult(False, f"Member `{args.user_id_or_name}` not found.")
    case_num = await _log_mod_case(ctx, "warn", member.id, args.reason)
    return ToolResult(True, f"Warned {member.display_name} (Case #{case_num}): {args.reason}")


async def handle_timeout_member(ctx: ExecutionContext, args: TimeoutMemberArgs) -> ToolResult:
    member = resolve_member(ctx.guild, args.user_id_or_name)
    if member is None:
        return ToolResult(False, f"Member `{args.user_id_or_name}` not found.")
    ok, msg = can_bot_moderate_member(ctx.bot_member, member)
    if not ok:
        return ToolResult(False, msg)
    until = None if args.duration_minutes == 0 else discord.utils.utcnow() + timedelta(minutes=args.duration_minutes)
    await member.timeout(until, reason=args.reason)
    case_num = await _log_mod_case(ctx, "timeout", member.id, args.reason, args.duration_minutes * 60)
    return ToolResult(True, f"Timed out {member.display_name} for {args.duration_minutes}m (Case #{case_num}).")


async def handle_kick_member(ctx: ExecutionContext, args: KickOrBanArgs) -> ToolResult:
    member = resolve_member(ctx.guild, args.user_id_or_name)
    if member is None:
        return ToolResult(False, f"Member `{args.user_id_or_name}` not found.")
    ok, msg = can_bot_moderate_member(ctx.bot_member, member)
    if not ok:
        return ToolResult(False, msg)
    await member.kick(reason=args.reason)
    case_num = await _log_mod_case(ctx, "kick", member.id, args.reason)
    return ToolResult(True, f"Kicked {member.display_name} (Case #{case_num}).")


async def handle_ban_member(ctx: ExecutionContext, args: KickOrBanArgs) -> ToolResult:
    member = resolve_member(ctx.guild, args.user_id_or_name)
    if member is None:
        return ToolResult(False, f"Member `{args.user_id_or_name}` not found.")
    ok, msg = can_bot_moderate_member(ctx.bot_member, member)
    if not ok:
        return ToolResult(False, msg)
    await member.ban(reason=args.reason, delete_message_days=args.delete_message_days)
    case_num = await _log_mod_case(ctx, "ban", member.id, args.reason)
    return ToolResult(True, f"Banned {member.display_name} (Case #{case_num}).")


async def handle_unban_member(ctx: ExecutionContext, args: UnbanMemberArgs) -> ToolResult:
    uid = int(args.user_id.strip("<@!>"))
    await ctx.guild.unban(discord.Object(id=uid), reason=args.reason)
    case_num = await _log_mod_case(ctx, "unban", uid, args.reason)
    return ToolResult(True, f"Unbanned user `{uid}` (Case #{case_num}).")


async def handle_purge_messages(ctx: ExecutionContext, args: PurgeMessagesArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if not isinstance(ch, discord.TextChannel):
        return ToolResult(False, f"Text channel `{args.channel_name_or_id}` not found.")

    fv = args.filter_value

    def _check(m: discord.Message) -> bool:
        if args.filter_mode == "bots_only":
            return m.author.bot
        if args.filter_mode == "links_only":
            return "http://" in m.content or "https://" in m.content
        if args.filter_mode == "contains_text" and fv:
            return fv.lower() in m.content.lower()
        if args.filter_mode == "by_user" and fv:
            target = resolve_member(ctx.guild, fv)
            return target is not None and m.author.id == target.id
        return True

    deleted = await ch.purge(limit=args.limit, check=_check)
    return ToolResult(True, f"Purged {len(deleted)} messages in <#{ch.id}>.")


async def handle_toggle_server_lockdown(ctx: ExecutionContext, args: ToggleServerLockdownArgs) -> ToolResult:
    count = 0
    everyone = ctx.guild.default_role
    for ch in ctx.guild.text_channels:
        ow = ch.overwrites_for(everyone)
        if args.locked and ow.send_messages is not False:
            ow.send_messages = False
            await ch.set_permissions(everyone, overwrite=ow, reason=args.reason)
            count += 1
        elif not args.locked and ow.send_messages is False:
            ow.send_messages = None
            await ch.set_permissions(everyone, overwrite=ow, reason=args.reason)
            count += 1
    state = "Locked down" if args.locked else "Lifted lockdown on"
    return ToolResult(True, f"{state} {count} text channels.")


async def handle_edit_server_settings(ctx: ExecutionContext, args: EditServerSettingsArgs) -> ToolResult:
    kwargs: dict[str, object] = {}
    if args.name is not None:
        kwargs["name"] = args.name
    if args.verification_level is not None:
        kwargs["verification_level"] = getattr(discord.VerificationLevel, args.verification_level)
    if args.afk_timeout_seconds is not None:
        kwargs["afk_timeout"] = args.afk_timeout_seconds
    if not kwargs:
        return ToolResult(False, "No server settings provided.")
    await ctx.guild.edit(**kwargs, reason=f"Operator edit by {ctx.actor.display_name}")  # type: ignore[arg-type]
    return ToolResult(True, "Updated server settings.")


async def handle_edit_bot_guild_profile(ctx: ExecutionContext, args: EditBotGuildProfileArgs) -> ToolResult:
    if args.nickname is not None:
        await ctx.bot_member.edit(nick=args.nickname or None)
    cfg = await get_or_create_guild(ctx.session, ctx.guild.id)
    if args.persona_preset is not None:
        cfg.persona_preset = args.persona_preset
    if args.profanity_mode is not None:
        cfg.profanity_mode = args.profanity_mode
    await ctx.session.flush()
    return ToolResult(True, "Updated bot's server profile and persona settings.")


async def handle_create_automod_rule(ctx: ExecutionContext, args: CreateAutomodRuleArgs) -> ToolResult:
    if args.block_invites:
        trigger = discord.AutoModTrigger(type=discord.AutoModRuleTriggerType.keyword, keyword_filter=["discord.gg/*", "discord.com/invite/*"])
    elif args.mention_limit is not None:
        trigger = discord.AutoModTrigger(type=discord.AutoModRuleTriggerType.mention_spam, mention_limit=args.mention_limit)
    else:
        trigger = discord.AutoModTrigger(type=discord.AutoModRuleTriggerType.keyword, keyword_filter=args.keywords or ["scam"])

    actions = [discord.AutoModRuleAction(type=discord.AutoModRuleActionType.block_message)]
    if args.timeout_seconds > 0:
        actions.append(
            discord.AutoModRuleAction(
                type=discord.AutoModRuleActionType.timeout,
                duration=timedelta(seconds=args.timeout_seconds),
            )
        )
    rule = await ctx.guild.create_automod_rule(
        name=args.name,
        event_type=discord.AutoModRuleEventType.message_send,
        trigger=trigger,
        actions=actions,
        enabled=True,
        reason=f"Created by {ctx.actor.display_name}",
    )
    return ToolResult(True, f"Created AutoMod rule **{rule.name}** (`{rule.id}`).")


async def _find_automod_rule(guild: discord.Guild, ref: str) -> discord.AutoModRule | None:
    rules = await guild.fetch_automod_rules()
    for r in rules:
        if (ref.isdigit() and r.id == int(ref)) or r.name.lower() == ref.lower():
            return r
    return None


async def handle_edit_automod_rule(ctx: ExecutionContext, args: EditAutomodRuleArgs) -> ToolResult:
    rule = await _find_automod_rule(ctx.guild, args.rule_name_or_id)
    if rule is None:
        return ToolResult(False, f"AutoMod rule `{args.rule_name_or_id}` not found.")
    kwargs: dict[str, object] = {}
    if args.enabled is not None:
        kwargs["enabled"] = args.enabled
    if args.keywords is not None:
        kwargs["trigger"] = discord.AutoModTrigger(
            type=discord.AutoModRuleTriggerType.keyword,
            keyword_filter=args.keywords,
        )
    await rule.edit(**kwargs)  # type: ignore[arg-type]
    return ToolResult(True, f"Updated AutoMod rule **{rule.name}**.")


async def handle_delete_automod_rule(ctx: ExecutionContext, args: DeleteAutomodRuleArgs) -> ToolResult:
    rule = await _find_automod_rule(ctx.guild, args.rule_name_or_id)
    if rule is None:
        return ToolResult(False, f"AutoMod rule `{args.rule_name_or_id}` not found.")
    await rule.delete()
    return ToolResult(True, f"Deleted AutoMod rule **{rule.name}**.")


async def handle_create_scheduled_event(ctx: ExecutionContext, args: CreateScheduledEventArgs) -> ToolResult:
    start = datetime.now(UTC) + timedelta(minutes=args.start_in_minutes)
    end = start + timedelta(minutes=args.duration_minutes)
    vc = resolve_channel(ctx.guild, args.voice_channel_name_or_id) if args.voice_channel_name_or_id else None
    if isinstance(vc, (discord.VoiceChannel, discord.StageChannel)):
        ev = await ctx.guild.create_scheduled_event(
            name=args.name,
            description=args.description,
            start_time=start,
            channel=vc,
            privacy_level=discord.PrivacyLevel.guild_only,
        )
    else:
        ev = await ctx.guild.create_scheduled_event(
            name=args.name,
            description=args.description,
            start_time=start,
            end_time=end,
            location=args.location or "Discord Server",
            entity_type=discord.EntityType.external,
            privacy_level=discord.PrivacyLevel.guild_only,
        )
    return ToolResult(True, f"Created scheduled event **{ev.name}**.")


async def handle_manage_webhook_or_invite(ctx: ExecutionContext, args: ManageWebhookOrInviteArgs) -> ToolResult:
    if args.action == "create_webhook":
        ch = resolve_channel(ctx.guild, args.channel_name_or_id or "")
        if not isinstance(ch, discord.TextChannel):
            return ToolResult(False, "Need a text channel to create a webhook.")
        wh = await ch.create_webhook(name=args.name_or_code)
        return ToolResult(True, f"Created webhook **{wh.name}** in <#{ch.id}>.")
    if args.action == "delete_webhook":
        for wh in await ctx.guild.webhooks():
            if (wh.name or "").lower() == args.name_or_code.lower() or str(wh.id) == args.name_or_code:
                await wh.delete()
                return ToolResult(True, f"Deleted webhook `{wh.name}`.")
        return ToolResult(False, f"Webhook `{args.name_or_code}` not found.")
    if args.action == "create_invite":
        ch = resolve_channel(ctx.guild, args.channel_name_or_id or "")
        if ch is None:
            return ToolResult(False, "Need a channel to create an invite.")
        inv = await ch.create_invite(max_uses=args.max_uses)
        return ToolResult(True, f"Created invite `{inv.url}`.")
    for inv in await ctx.guild.invites():
        if inv.code == args.name_or_code:
            await inv.delete()
            return ToolResult(True, f"Revoked invite `{inv.code}`.")
    return ToolResult(False, f"Invite `{args.name_or_code}` not found.")


MOD_AND_GUILD_HANDLERS: dict[str, ToolHandler] = {
    "warn_member": handle_warn_member,  # type: ignore[dict-item]
    "timeout_member": handle_timeout_member,  # type: ignore[dict-item]
    "kick_member": handle_kick_member,  # type: ignore[dict-item]
    "ban_member": handle_ban_member,  # type: ignore[dict-item]
    "unban_member": handle_unban_member,  # type: ignore[dict-item]
    "purge_messages": handle_purge_messages,  # type: ignore[dict-item]
    "toggle_server_lockdown": handle_toggle_server_lockdown,  # type: ignore[dict-item]
    "edit_server_settings": handle_edit_server_settings,  # type: ignore[dict-item]
    "edit_bot_guild_profile": handle_edit_bot_guild_profile,  # type: ignore[dict-item]
    "create_automod_rule": handle_create_automod_rule,  # type: ignore[dict-item]
    "edit_automod_rule": handle_edit_automod_rule,  # type: ignore[dict-item]
    "delete_automod_rule": handle_delete_automod_rule,  # type: ignore[dict-item]
    "create_scheduled_event": handle_create_scheduled_event,  # type: ignore[dict-item]
    "manage_webhook_or_invite": handle_manage_webhook_or_invite,  # type: ignore[dict-item]
}
