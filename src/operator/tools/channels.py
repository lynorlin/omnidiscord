"""Category, Channel & Thread operator tool handlers (12 tools)."""

from __future__ import annotations

import discord

from src.operator.schemas import (
    ArchiveOrLockThreadArgs,
    CloneChannelArgs,
    CreateCategoryArgs,
    CreateChannelArgs,
    CreateThreadArgs,
    DeleteChannelArgs,
    EditChannelArgs,
    LockUnlockChannelArgs,
    ReorderChannelsArgs,
    SetChannelOverwritesArgs,
    SyncChannelOverwritesArgs,
)
from src.operator.tools.common import ExecutionContext, ToolHandler, ToolResult
from src.operator.validator import resolve_channel, resolve_member, resolve_role


def _build_private_overwrites(
    guild: discord.Guild,
    bot_member: discord.Member,
    role_names: list[str],
) -> dict[discord.Role | discord.Member | discord.Object, discord.PermissionOverwrite]:
    overwrites: dict[discord.Role | discord.Member | discord.Object, discord.PermissionOverwrite] = {}
    if not role_names:
        return overwrites
    overwrites[guild.default_role] = discord.PermissionOverwrite(view_channel=False)
    overwrites[bot_member] = discord.PermissionOverwrite(view_channel=True, send_messages=True, connect=True)
    for name in role_names:
        role = resolve_role(guild, name)
        if role is not None:
            overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, connect=True)
    return overwrites


async def handle_create_category(ctx: ExecutionContext, args: CreateCategoryArgs) -> ToolResult:
    overwrites = _build_private_overwrites(ctx.guild, ctx.bot_member, args.private_for_role_names)
    cat = await ctx.guild.create_category(
        name=args.name,
        overwrites=overwrites,
        position=args.position if args.position is not None else discord.utils.MISSING,
        reason=f"Operator requested by {ctx.actor.display_name}",
    )
    ctx.created_channel_ids.append(cat.id)
    return ToolResult(True, f"Created category **{cat.name}** (`{cat.id}`).")


async def handle_create_channel(ctx: ExecutionContext, args: CreateChannelArgs) -> ToolResult:
    category = None
    if args.category_name_or_id:
        resolved = resolve_channel(ctx.guild, args.category_name_or_id)
        if isinstance(resolved, discord.CategoryChannel):
            category = resolved

    overwrites = _build_private_overwrites(ctx.guild, ctx.bot_member, args.private_for_role_names)
    reason = f"Operator requested by {ctx.actor.display_name}"

    if args.channel_type == "voice":
        ch = await ctx.guild.create_voice_channel(
            name=args.name,
            category=category,
            overwrites=overwrites,
            user_limit=args.user_limit,
            reason=reason,
        )
    elif args.channel_type == "stage":
        ch = await ctx.guild.create_stage_channel(
            name=args.name,
            category=category,
            overwrites=overwrites,
            reason=reason,
        )
    elif args.channel_type == "forum":
        ch = await ctx.guild.create_forum(
            name=args.name,
            category=category,
            overwrites=overwrites,
            topic=args.topic or discord.utils.MISSING,
            nsfw=args.nsfw,
            slowmode_delay=args.slowmode_seconds,
            reason=reason,
        )
    else:
        ch = await ctx.guild.create_text_channel(
            name=args.name,
            category=category,
            overwrites=overwrites,
            topic=args.topic or discord.utils.MISSING,
            slowmode_delay=args.slowmode_seconds,
            nsfw=args.nsfw,
            news=(args.channel_type == "announcement"),
            reason=reason,
        )

    ctx.created_channel_ids.append(ch.id)
    return ToolResult(True, f"Created {args.channel_type} channel <#{ch.id}>.")


async def handle_edit_channel(ctx: ExecutionContext, args: EditChannelArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if ch is None:
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found.")

    kwargs: dict[str, object] = {}
    if args.new_name is not None:
        kwargs["name"] = args.new_name
    if args.topic is not None and hasattr(ch, "topic"):
        kwargs["topic"] = args.topic
    if args.slowmode_seconds is not None and hasattr(ch, "slowmode_delay"):
        kwargs["slowmode_delay"] = args.slowmode_seconds
    if args.nsfw is not None and hasattr(ch, "nsfw"):
        kwargs["nsfw"] = args.nsfw
    if args.user_limit is not None and hasattr(ch, "user_limit"):
        kwargs["user_limit"] = args.user_limit
    if args.category_name_or_id is not None:
        cat = resolve_channel(ctx.guild, args.category_name_or_id)
        if not isinstance(cat, discord.CategoryChannel):
            return ToolResult(False, f"Category `{args.category_name_or_id}` not found.")
        kwargs["category"] = cat

    await ch.edit(**kwargs, reason=f"Operator edit by {ctx.actor.display_name}")  # type: ignore[arg-type]
    return ToolResult(True, f"Updated channel <#{ch.id}>.")


async def handle_delete_channel(ctx: ExecutionContext, args: DeleteChannelArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if ch is None:
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found.")
    name = ch.name
    if isinstance(ch, discord.CategoryChannel) and args.delete_children_if_category:
        for child in list(ch.channels):
            await child.delete(reason=args.reason)
    await ch.delete(reason=args.reason)
    return ToolResult(True, f"Deleted channel `{name}`.")


async def handle_clone_channel(ctx: ExecutionContext, args: CloneChannelArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if ch is None:
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found.")
    cloned = await ch.clone(name=args.new_name or f"{ch.name}-copy", reason=f"Cloned by {ctx.actor.display_name}")
    ctx.created_channel_ids.append(cloned.id)
    return ToolResult(True, f"Cloned `{ch.name}` -> <#{cloned.id}>.")


async def handle_reorder_channels(ctx: ExecutionContext, args: ReorderChannelsArgs) -> ToolResult:
    category = None
    if args.category_name_or_id:
        cat = resolve_channel(ctx.guild, args.category_name_or_id)
        if isinstance(cat, discord.CategoryChannel):
            category = cat
    moved = 0
    for idx, ref in enumerate(args.channel_names_or_ids):
        ch = resolve_channel(ctx.guild, ref)
        if isinstance(ch, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel, discord.ForumChannel)):
            await ch.edit(position=idx, category=category or ch.category)
            moved += 1
    return ToolResult(True, f"Reordered {moved} channels.")


async def handle_set_channel_overwrites(ctx: ExecutionContext, args: SetChannelOverwritesArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if ch is None:
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found.")

    target: discord.Role | discord.Member | None
    if args.target_role_or_user.strip().lower() in {"everyone", "@everyone"}:
        target = ctx.guild.default_role
    else:
        target = resolve_role(ctx.guild, args.target_role_or_user) or resolve_member(
            ctx.guild, args.target_role_or_user
        )
    if target is None:
        return ToolResult(False, f"Role or member `{args.target_role_or_user}` not found.")

    ow = ch.overwrites_for(target)
    valid_flags = set(discord.Permissions.VALID_FLAGS)
    for perm_name in args.allow:
        key = perm_name.strip().lower()
        if key in valid_flags:
            setattr(ow, key, True)
    for perm_name in args.deny:
        key = perm_name.strip().lower()
        if key in valid_flags:
            setattr(ow, key, False)

    await ch.set_permissions(target, overwrite=ow, reason=f"Operator overwrite by {ctx.actor.display_name}")
    return ToolResult(True, f"Updated permissions for `{target}` on <#{ch.id}>.")


async def handle_sync_channel_overwrites(ctx: ExecutionContext, args: SyncChannelOverwritesArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if not isinstance(ch, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel, discord.ForumChannel)):
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found or has no parent category.")
    await ch.edit(sync_permissions=True, reason=f"Synced by {ctx.actor.display_name}")
    return ToolResult(True, f"Synced <#{ch.id}> permissions with its category.")


async def _set_lock(ctx: ExecutionContext, args: LockUnlockChannelArgs, locked: bool) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if ch is None:
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found.")
    target = (
        ctx.guild.default_role
        if args.target_role.strip().lower() in {"everyone", "@everyone"}
        else resolve_role(ctx.guild, args.target_role)
    )
    if target is None:
        return ToolResult(False, f"Role `{args.target_role}` not found.")
    ow = ch.overwrites_for(target)
    val: bool | None = False if locked else None
    ow.send_messages = val
    ow.connect = val
    await ch.set_permissions(target, overwrite=ow, reason=args.reason)
    state = "Locked" if locked else "Unlocked"
    return ToolResult(True, f"{state} <#{ch.id}> for `@{target.name}`.")


async def handle_lock_channel(ctx: ExecutionContext, args: LockUnlockChannelArgs) -> ToolResult:
    return await _set_lock(ctx, args, locked=True)


async def handle_unlock_channel(ctx: ExecutionContext, args: LockUnlockChannelArgs) -> ToolResult:
    return await _set_lock(ctx, args, locked=False)


async def handle_create_thread(ctx: ExecutionContext, args: CreateThreadArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if not isinstance(ch, (discord.TextChannel, discord.ForumChannel)):
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` is not a text or forum channel.")
    if isinstance(ch, discord.ForumChannel):
        thread, _ = await ch.create_thread(
            name=args.name,
            content=args.starter_message or "Thread created.",
            auto_archive_duration=args.auto_archive_minutes,
        )
    else:
        thread = await ch.create_thread(
            name=args.name,
            type=discord.ChannelType.private_thread if args.private else discord.ChannelType.public_thread,
            auto_archive_duration=args.auto_archive_minutes,
        )
        if args.starter_message:
            await thread.send(args.starter_message)
    return ToolResult(True, f"Created thread <#{thread.id}>.")


async def handle_archive_or_lock_thread(ctx: ExecutionContext, args: ArchiveOrLockThreadArgs) -> ToolResult:
    target = None
    ref = args.thread_id_or_name.strip().strip("<#>")
    for th in ctx.guild.threads:
        if (ref.isdigit() and th.id == int(ref)) or th.name.lower() == ref.lower():
            target = th
            break
    if target is None:
        return ToolResult(False, f"Active thread `{args.thread_id_or_name}` not found.")
    await target.edit(archived=args.archived, locked=args.locked)
    return ToolResult(True, f"Updated thread `{target.name}` (archived={args.archived}, locked={args.locked}).")


CHANNEL_HANDLERS: dict[str, ToolHandler] = {
    "create_category": handle_create_category,  # type: ignore[dict-item]
    "create_channel": handle_create_channel,  # type: ignore[dict-item]
    "edit_channel": handle_edit_channel,  # type: ignore[dict-item]
    "delete_channel": handle_delete_channel,  # type: ignore[dict-item]
    "clone_channel": handle_clone_channel,  # type: ignore[dict-item]
    "reorder_channels": handle_reorder_channels,  # type: ignore[dict-item]
    "set_channel_overwrites": handle_set_channel_overwrites,  # type: ignore[dict-item]
    "sync_channel_overwrites": handle_sync_channel_overwrites,  # type: ignore[dict-item]
    "lock_channel": handle_lock_channel,  # type: ignore[dict-item]
    "unlock_channel": handle_unlock_channel,  # type: ignore[dict-item]
    "create_thread": handle_create_thread,  # type: ignore[dict-item]
    "archive_or_lock_thread": handle_archive_or_lock_thread,  # type: ignore[dict-item]
}
