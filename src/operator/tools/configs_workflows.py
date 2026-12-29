"""Workflows, Blueprints, Forum, Audit Log, Tag, Feed & Analytics tool handlers (17 tools)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import discord
from sqlalchemy import func, select

from src.db.models import (
    AutoResponder,
    CountingState,
    CustomTag,
    ForumRule,
    ServerAnalyticsDaily,
    ServerWorkflow,
    SocialFeed,
)
from src.db.repository import get_or_create_guild, set_module_enabled
from src.operator.schemas import (
    ApplyServerBlueprintArgs,
    ConfigureAuditLogRoutesArgs,
    ConfigureAutoSlowmodeArgs,
    ConfigureAutoThreadArgs,
    ConfigureBirthdaysArgs,
    ConfigureCountingChannelArgs,
    ConfigureForumTagsArgs,
    ConfigureInviteTrackerArgs,
    ConfigureSocialFeedArgs,
    CreateAutoResponderArgs,
    CreateCustomTagArgs,
    CreateWorkflowArgs,
    EmptyArgs,
    ExportServerAnalyticsArgs,
    RunSecurityHardeningArgs,
    WorkflowToggleDeleteArgs,
)
from src.operator.tools.common import ExecutionContext, ToolHandler, ToolResult
from src.operator.validator import resolve_channel, resolve_role

BLUEPRINT_LAYOUTS: dict[str, dict[str, object]] = {
    "gaming": {
        "roles": ["VIP", "Squad Leader", "Gamer"],
        "categories": {
            "Welcome & Info": ["rules", "announcements", "roles"],
            "Community": ["general", "memes", "lfg-party", "clips-showcase"],
            "Voice Lounges": ["VC: Chill Lounge", "VC: Squad 1", "VC: Squad 2"],
        },
    },
    "creator": {
        "roles": ["Channel Member", "Subscriber", "Viewer"],
        "categories": {
            "Start Here": ["rules", "announcements", "upload-alerts"],
            "Hangout": ["general", "stream-chat", "suggestions", "fan-art"],
            "Voice": ["VC: Community Stage", "VC: Watch Party"],
        },
    },
    "coding_support": {
        "roles": ["Maintainer", "Contributor", "Helper"],
        "categories": {
            "Project Info": ["rules", "changelog", "github-updates"],
            "Discussion": ["general", "showcase", "off-topic"],
            "Support": ["forum:help-desk", "bug-reports"],
        },
    },
    "hangout": {
        "roles": ["Regular", "Night Owl", "DJ"],
        "categories": {
            "Lobby": ["welcome", "updates", "general", "bot-games"],
            "Voice": ["VC: Main Hangout", "VC: Late Night"],
        },
    },
    "friends_private": {
        "roles": ["Homie"],
        "categories": {
            "The Spot": ["chat", "clips", "music-and-bot"],
            "Voice": ["VC: Couch", "VC: Gaming"],
        },
    },
}


async def handle_create_workflow(ctx: ExecutionContext, args: CreateWorkflowArgs) -> ToolResult:
    wf = ServerWorkflow(
        guild_id=ctx.guild.id,
        name=args.name[:128],
        trigger_type=args.trigger_type,
        conditions_json=json.dumps(args.conditions),
        actions_json=json.dumps(args.actions),
        cooldown_sec=args.cooldown_sec,
        enabled=True,
    )
    ctx.session.add(wf)
    await ctx.session.flush()
    return ToolResult(True, f"Created workflow **{wf.name}** (`#{wf.id}`, trigger=`{wf.trigger_type}`).")


async def _find_workflow(ctx: ExecutionContext, ref: str) -> ServerWorkflow | None:
    if ref.isdigit():
        wf = await ctx.session.get(ServerWorkflow, int(ref))
        if wf and wf.guild_id == ctx.guild.id:
            return wf
    stmt = select(ServerWorkflow).where(ServerWorkflow.guild_id == ctx.guild.id)
    for row in (await ctx.session.execute(stmt)).scalars().all():
        if row.name.lower() == ref.lower():
            return row
    return None


async def handle_toggle_workflow(ctx: ExecutionContext, args: WorkflowToggleDeleteArgs) -> ToolResult:
    wf = await _find_workflow(ctx, args.workflow_id_or_name)
    if wf is None:
        return ToolResult(False, f"Workflow `{args.workflow_id_or_name}` not found.")
    wf.enabled = args.enabled
    await ctx.session.flush()
    return ToolResult(True, f"Workflow **{wf.name}** is now `{'ENABLED' if args.enabled else 'PAUSED'}`.")


async def handle_delete_workflow(ctx: ExecutionContext, args: WorkflowToggleDeleteArgs) -> ToolResult:
    wf = await _find_workflow(ctx, args.workflow_id_or_name)
    if wf is None:
        return ToolResult(False, f"Workflow `{args.workflow_id_or_name}` not found.")
    name = wf.name
    await ctx.session.delete(wf)
    await ctx.session.flush()
    return ToolResult(True, f"Deleted workflow **{name}**.")


async def handle_list_workflows(ctx: ExecutionContext, _: EmptyArgs) -> ToolResult:
    stmt = select(ServerWorkflow).where(ServerWorkflow.guild_id == ctx.guild.id)
    rows = (await ctx.session.execute(stmt)).scalars().all()
    if not rows:
        return ToolResult(True, "No workflows configured yet.")
    summary = ", ".join(f"`#{w.id}` {w.name} ({'ON' if w.enabled else 'OFF'})" for w in rows[:15])
    return ToolResult(True, f"Workflows: {summary}")


async def handle_apply_server_blueprint(ctx: ExecutionContext, args: ApplyServerBlueprintArgs) -> ToolResult:
    bp = BLUEPRINT_LAYOUTS.get(args.blueprint_name)
    if bp is None:
        return ToolResult(False, f"Unknown blueprint `{args.blueprint_name}`.")

    existing_roles = {r.name.lower() for r in ctx.guild.roles}
    created_r = 0
    for role_name in bp["roles"]:  # type: ignore[attr-defined]
        if role_name.lower() not in existing_roles:
            r = await ctx.guild.create_role(name=role_name, reason=f"Blueprint {args.blueprint_name}")
            ctx.created_role_ids.append(r.id)
            created_r += 1

    created_c = 0
    existing_cats = {c.name.lower(): c for c in ctx.guild.categories}
    for cat_name, ch_list in bp["categories"].items():  # type: ignore[attr-defined]
        cat = existing_cats.get(cat_name.lower())
        if cat is None:
            cat = await ctx.guild.create_category(cat_name, reason=f"Blueprint {args.blueprint_name}")
            ctx.created_channel_ids.append(cat.id)
            created_c += 1
        existing_in_cat = {c.name.lower() for c in cat.channels}
        for raw_ch in ch_list:
            if raw_ch.startswith("VC: "):
                vc_name = raw_ch[4:]
                if vc_name.lower() not in existing_in_cat:
                    ch = await ctx.guild.create_voice_channel(vc_name, category=cat)
                    ctx.created_channel_ids.append(ch.id)
                    created_c += 1
            elif raw_ch.startswith("forum:"):
                f_name = raw_ch[6:]
                if f_name.lower() not in existing_in_cat:
                    ch = await ctx.guild.create_forum(f_name, category=cat)
                    ctx.created_channel_ids.append(ch.id)
                    created_c += 1
            elif raw_ch.lower() not in existing_in_cat:
                ch = await ctx.guild.create_text_channel(raw_ch, category=cat)
                ctx.created_channel_ids.append(ch.id)
                created_c += 1

    return ToolResult(
        True,
        f"Applied **{args.blueprint_name}** blueprint (created {created_r} roles and {created_c} categories/channels).",
    )


async def handle_configure_auto_slowmode(ctx: ExecutionContext, args: ConfigureAutoSlowmodeArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if ch is None:
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found.")
    rule = await ctx.session.get(ForumRule, ch.id)
    if rule is None:
        rule = ForumRule(channel_id=ch.id, guild_id=ctx.guild.id)
        ctx.session.add(rule)
    rule.auto_slowmode_threshold = args.messages_per_10s_threshold
    rule.solved_tag_name = args.solved_tag_name
    await ctx.session.flush()
    return ToolResult(True, f"Configured auto-slowmode on <#{ch.id}> at `{args.messages_per_10s_threshold}` msgs/10s.")


async def handle_configure_forum_tags(ctx: ExecutionContext, args: ConfigureForumTagsArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.forum_channel_name_or_id)
    if not isinstance(ch, discord.ForumChannel):
        return ToolResult(False, f"Forum channel `{args.forum_channel_name_or_id}` not found.")
    existing = {t.name.lower() for t in ch.available_tags}
    new_tags = list(ch.available_tags)
    for tname in args.tag_names:
        if tname.lower() not in existing and len(new_tags) < 20:
            new_tags.append(discord.ForumTag(name=tname[:20]))
    await ch.edit(available_tags=new_tags)
    rule = await ctx.session.get(ForumRule, ch.id)
    if rule is None:
        rule = ForumRule(channel_id=ch.id, guild_id=ctx.guild.id)
        ctx.session.add(rule)
    if args.auto_reply_checklist:
        rule.auto_reply_checklist = args.auto_reply_checklist
    await ctx.session.flush()
    return ToolResult(True, f"Updated forum tags & helper checklist on <#{ch.id}>.")


async def handle_configure_auto_thread(ctx: ExecutionContext, args: ConfigureAutoThreadArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if ch is None:
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found.")
    await set_module_enabled(
        ctx.session,
        ctx.guild.id,
        "autopublish",
        True,
        {"auto_thread_channel_id": ch.id, "auto_thread_enabled": args.enabled, "thread_prefix": args.thread_prefix},
    )
    return ToolResult(True, f"Auto-thread set to `{args.enabled}` for <#{ch.id}>.")


async def handle_configure_audit_log_routes(ctx: ExecutionContext, args: ConfigureAuditLogRoutesArgs) -> ToolResult:
    cfg = await get_or_create_guild(ctx.session, ctx.guild.id)
    mapping = {
        "audit_log_channel": "audit_log_channel_id",
        "mod_log_channel": "mod_log_channel_id",
        "message_log_channel": "message_log_channel_id",
        "voice_log_channel": "voice_log_channel_id",
        "member_log_channel": "member_log_channel_id",
    }
    updated = 0
    for arg_name, col_name in mapping.items():
        ref = getattr(args, arg_name)
        if ref:
            ch = resolve_channel(ctx.guild, ref)
            if ch is not None:
                setattr(cfg, col_name, ch.id)
                updated += 1
    await ctx.session.flush()
    return ToolResult(True, f"Updated {updated} audit-log channel route(s).")


async def handle_create_custom_tag(ctx: ExecutionContext, args: CreateCustomTagArgs) -> ToolResult:
    name = args.name.strip().lower()
    stmt = select(CustomTag).where(CustomTag.guild_id == ctx.guild.id, CustomTag.name == name)
    tag = (await ctx.session.execute(stmt)).scalar_one_or_none()
    if tag is None:
        tag = CustomTag(guild_id=ctx.guild.id, name=name, content=args.content, author_id=ctx.actor.id)
        ctx.session.add(tag)
    else:
        tag.content = args.content
    await ctx.session.flush()
    return ToolResult(True, f"Saved `/tag {name}`.")


async def handle_create_auto_responder(ctx: ExecutionContext, args: CreateAutoResponderArgs) -> ToolResult:
    ar = AutoResponder(
        guild_id=ctx.guild.id,
        trigger_pattern=args.trigger_pattern,
        match_type=args.match_type,
        response_template=args.response_template,
        cooldown_sec=args.cooldown_sec,
        enabled=True,
    )
    ctx.session.add(ar)
    await ctx.session.flush()
    return ToolResult(True, f"Added auto-responder for `{args.trigger_pattern}` ({args.match_type}).")


async def handle_configure_social_feed(ctx: ExecutionContext, args: ConfigureSocialFeedArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.target_channel_name_or_id)
    if ch is None:
        return ToolResult(False, f"Channel `{args.target_channel_name_or_id}` not found.")
    ctx.session.add(
        SocialFeed(
            guild_id=ctx.guild.id,
            platform=args.platform,
            feed_url=args.feed_url,
            target_channel_id=ch.id,
            enabled=True,
        )
    )
    await ctx.session.flush()
    return ToolResult(True, f"Subscribed <#{ch.id}> to {args.platform} feed.")


async def handle_configure_invite_tracker(ctx: ExecutionContext, args: ConfigureInviteTrackerArgs) -> ToolResult:
    patch: dict[str, object] = {}
    if args.log_channel_name_or_id:
        ch = resolve_channel(ctx.guild, args.log_channel_name_or_id)
        if ch is not None:
            patch["log_channel_id"] = ch.id
    await set_module_enabled(ctx.session, ctx.guild.id, "invites", args.enabled, patch)
    return ToolResult(True, f"Invite tracker is now `{'ON' if args.enabled else 'OFF'}`.")


async def handle_configure_birthdays(ctx: ExecutionContext, args: ConfigureBirthdaysArgs) -> ToolResult:
    patch: dict[str, object] = {}
    if args.announce_channel_name_or_id:
        ch = resolve_channel(ctx.guild, args.announce_channel_name_or_id)
        if ch is not None:
            patch["announce_channel_id"] = ch.id
    if args.birthday_role_name_or_id:
        role = resolve_role(ctx.guild, args.birthday_role_name_or_id)
        if role is not None:
            patch["birthday_role_id"] = role.id
    await set_module_enabled(ctx.session, ctx.guild.id, "birthdays", args.enabled, patch)
    return ToolResult(True, f"Birthdays module is now `{'ON' if args.enabled else 'OFF'}`.")


async def handle_configure_counting_channel(ctx: ExecutionContext, args: ConfigureCountingChannelArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if ch is None:
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found.")
    row = await ctx.session.get(CountingState, ch.id)
    if row is None:
        row = CountingState(channel_id=ch.id, guild_id=ctx.guild.id, mode=args.mode)
        ctx.session.add(row)
    else:
        row.mode = args.mode
    await ctx.session.flush()
    return ToolResult(True, f"Configured <#{ch.id}> as a `{args.mode}` channel.")


async def handle_run_security_hardening(ctx: ExecutionContext, args: RunSecurityHardeningArgs) -> ToolResult:
    if not args.revoke_everyone_dangerous_overwrites:
        return ToolResult(True, "No security changes requested.")
    everyone = ctx.guild.default_role
    fixed = 0

    # Revoke dangerous guild-wide @everyone flags (including UseExternalApps raid vector)
    ev_perms = discord.Permissions(everyone.permissions.value)
    if ev_perms.use_external_apps or ev_perms.mention_everyone:
        ev_perms.use_external_apps = False
        ev_perms.mention_everyone = False
        await everyone.edit(permissions=ev_perms, reason="Security hardening: revoke external apps & @everyone ping")
        fixed += 1

    for ch in ctx.guild.channels:
        if isinstance(ch, discord.CategoryChannel):
            continue
        ow = ch.overwrites_for(everyone)
        changed = False
        for flag in ("mention_everyone", "manage_messages", "manage_channels", "manage_webhooks", "use_external_apps"):
            if getattr(ow, flag) is True:
                setattr(ow, flag, None)
                changed = True
        if changed:
            await ch.set_permissions(everyone, overwrite=ow, reason="Security hardening")
            fixed += 1
    return ToolResult(True, f"Hardened `@everyone` permissions & blocked external-app spam across {fixed} target(s).")


async def handle_export_server_analytics(ctx: ExecutionContext, args: ExportServerAnalyticsArgs) -> ToolResult:
    since = (datetime.now(UTC) - timedelta(days=args.days)).strftime("%Y-%m-%d")
    stmt = select(
        func.coalesce(func.sum(ServerAnalyticsDaily.messages_count), 0),
        func.coalesce(func.sum(ServerAnalyticsDaily.joins_count), 0),
        func.coalesce(func.sum(ServerAnalyticsDaily.leaves_count), 0),
        func.coalesce(func.sum(ServerAnalyticsDaily.voice_minutes), 0),
    ).where(ServerAnalyticsDaily.guild_id == ctx.guild.id, ServerAnalyticsDaily.day_iso >= since)
    msgs, joins, leaves, voice_min = (await ctx.session.execute(stmt)).one()
    return ToolResult(
        True,
        f"Last {args.days}d stats: `{msgs}` messages, `+{joins}/-{leaves}` members, `{voice_min}` voice mins.",
    )


CONFIG_WORKFLOW_HANDLERS: dict[str, ToolHandler] = {
    "create_workflow": handle_create_workflow,  # type: ignore[dict-item]
    "toggle_workflow": handle_toggle_workflow,  # type: ignore[dict-item]
    "delete_workflow": handle_delete_workflow,  # type: ignore[dict-item]
    "list_workflows": handle_list_workflows,  # type: ignore[dict-item]
    "apply_server_blueprint": handle_apply_server_blueprint,  # type: ignore[dict-item]
    "configure_auto_slowmode": handle_configure_auto_slowmode,  # type: ignore[dict-item]
    "configure_forum_tags": handle_configure_forum_tags,  # type: ignore[dict-item]
    "configure_auto_thread": handle_configure_auto_thread,  # type: ignore[dict-item]
    "configure_audit_log_routes": handle_configure_audit_log_routes,  # type: ignore[dict-item]
    "create_custom_tag": handle_create_custom_tag,  # type: ignore[dict-item]
    "create_auto_responder": handle_create_auto_responder,  # type: ignore[dict-item]
    "configure_social_feed": handle_configure_social_feed,  # type: ignore[dict-item]
    "configure_invite_tracker": handle_configure_invite_tracker,  # type: ignore[dict-item]
    "configure_birthdays": handle_configure_birthdays,  # type: ignore[dict-item]
    "configure_counting_channel": handle_configure_counting_channel,  # type: ignore[dict-item]
    "run_security_hardening": handle_run_security_hardening,  # type: ignore[dict-item]
    "export_server_analytics": handle_export_server_analytics,  # type: ignore[dict-item]
}
