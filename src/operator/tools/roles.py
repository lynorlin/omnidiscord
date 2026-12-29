"""Role, Member & Messaging/Poll operator tool handlers (15 tools)."""

from __future__ import annotations

import json
from datetime import timedelta

import discord
from sqlalchemy import select

from src.db.models import MemberLevel, RoleMenu
from src.operator.schemas import (
    BulkRoleActionArgs,
    ConfigureVerificationGateArgs,
    CreateNativePollArgs,
    CreateRoleArgs,
    CreateRoleMenuArgs,
    DeleteRoleArgs,
    EditBotMessageArgs,
    EditRoleArgs,
    MemberRoleArgs,
    PinOrUnpinMessageArgs,
    ReorderRolesArgs,
    SendComponentsV2CardArgs,
    SendMessageArgs,
    SetNicknameArgs,
)
from src.operator.tools.common import ExecutionContext, ToolHandler, ToolResult
from src.operator.validator import resolve_channel, resolve_member, resolve_role
from src.utils.permissions import can_bot_manage_role


def _parse_color(hex_str: str) -> discord.Colour:
    cleaned = hex_str.strip().lstrip("#")
    try:
        return discord.Colour(int(cleaned, 16))
    except ValueError:
        return discord.Colour.blurple()


def _build_permissions(names: list[str], base_value: int = 0) -> discord.Permissions:
    perms = discord.Permissions(base_value)
    valid = set(discord.Permissions.VALID_FLAGS)
    for item in names:
        flag = item.strip().lower()
        if flag in valid:
            setattr(perms, flag, True)
    return perms


async def handle_create_role(ctx: ExecutionContext, args: CreateRoleArgs) -> ToolResult:
    perms = _build_permissions(args.permissions)
    role = await ctx.guild.create_role(
        name=args.name,
        colour=_parse_color(args.color_hex),
        hoist=args.hoist,
        mentionable=args.mentionable,
        permissions=perms,
        reason=f"Operator created by {ctx.actor.display_name}",
    )
    ctx.created_role_ids.append(role.id)
    return ToolResult(True, f"Created role <@&{role.id}>.")


async def handle_edit_role(ctx: ExecutionContext, args: EditRoleArgs) -> ToolResult:
    role = resolve_role(ctx.guild, args.role_name_or_id)
    if role is None:
        return ToolResult(False, f"Role `{args.role_name_or_id}` not found.")
    ok, msg = can_bot_manage_role(ctx.bot_member, role)
    if not ok:
        return ToolResult(False, msg)

    perms = discord.Permissions(role.permissions.value)
    valid = set(discord.Permissions.VALID_FLAGS)
    for g in args.grant_permissions:
        if g.lower() in valid:
            setattr(perms, g.lower(), True)
    for r in args.revoke_permissions:
        if r.lower() in valid:
            setattr(perms, r.lower(), False)

    await role.edit(
        name=args.new_name if args.new_name is not None else role.name,
        colour=_parse_color(args.color_hex) if args.color_hex is not None else role.colour,
        hoist=args.hoist if args.hoist is not None else role.hoist,
        mentionable=args.mentionable if args.mentionable is not None else role.mentionable,
        permissions=perms,
        reason=f"Operator edit by {ctx.actor.display_name}",
    )
    return ToolResult(True, f"Updated role `@{role.name}`.")


async def handle_delete_role(ctx: ExecutionContext, args: DeleteRoleArgs) -> ToolResult:
    role = resolve_role(ctx.guild, args.role_name_or_id)
    if role is None:
        return ToolResult(False, f"Role `{args.role_name_or_id}` not found.")
    ok, msg = can_bot_manage_role(ctx.bot_member, role)
    if not ok:
        return ToolResult(False, msg)
    name = role.name
    await role.delete(reason=args.reason)
    return ToolResult(True, f"Deleted role `@{name}`.")


async def handle_reorder_roles(ctx: ExecutionContext, args: ReorderRolesArgs) -> ToolResult:
    max_pos = max(1, ctx.bot_member.top_role.position - 1)
    positions: dict[discord.abc.Snowflake, int] = {}
    cursor = max_pos
    for ref in args.role_names_or_ids_top_to_bottom:
        role = resolve_role(ctx.guild, ref)
        if role is None:
            continue
        ok, _ = can_bot_manage_role(ctx.bot_member, role)
        if ok and cursor >= 1:
            positions[role] = cursor
            cursor -= 1
    if not positions:
        return ToolResult(False, "No manageable roles found to reorder.")
    await ctx.guild.edit_role_positions(positions=positions)
    return ToolResult(True, f"Reordered {len(positions)} roles.")


async def handle_assign_role(ctx: ExecutionContext, args: MemberRoleArgs) -> ToolResult:
    member = resolve_member(ctx.guild, args.user_id_or_name)
    role = resolve_role(ctx.guild, args.role_name_or_id)
    if member is None or role is None:
        return ToolResult(False, "Member or role not found.")
    ok, msg = can_bot_manage_role(ctx.bot_member, role)
    if not ok:
        return ToolResult(False, msg)
    await member.add_roles(role, reason=f"Operator assign by {ctx.actor.display_name}")
    return ToolResult(True, f"Gave `@{role.name}` to {member.display_name}.")


async def handle_remove_role(ctx: ExecutionContext, args: MemberRoleArgs) -> ToolResult:
    member = resolve_member(ctx.guild, args.user_id_or_name)
    role = resolve_role(ctx.guild, args.role_name_or_id)
    if member is None or role is None:
        return ToolResult(False, "Member or role not found.")
    ok, msg = can_bot_manage_role(ctx.bot_member, role)
    if not ok:
        return ToolResult(False, msg)
    await member.remove_roles(role, reason=f"Operator remove by {ctx.actor.display_name}")
    return ToolResult(True, f"Removed `@{role.name}` from {member.display_name}.")


async def handle_bulk_role_action(ctx: ExecutionContext, args: BulkRoleActionArgs) -> ToolResult:
    role = resolve_role(ctx.guild, args.role_name_or_id)
    if role is None:
        return ToolResult(False, f"Role `{args.role_name_or_id}` not found.")
    ok, msg = can_bot_manage_role(ctx.bot_member, role)
    if not ok:
        return ToolResult(False, msg)

    targets: list[discord.Member] = []
    if args.filter_type == "all_humans":
        targets = [m for m in ctx.guild.members if not m.bot]
    elif args.filter_type == "all_bots":
        targets = [m for m in ctx.guild.members if m.bot]
    elif args.filter_type == "has_role" and args.filter_value is not None:
        req = resolve_role(ctx.guild, str(args.filter_value))
        if req is not None:
            targets = [m for m in ctx.guild.members if req in m.roles]
    elif args.filter_type == "min_level" and args.filter_value is not None:
        min_lvl = int(args.filter_value)
        stmt = select(MemberLevel.user_id).where(
            MemberLevel.guild_id == ctx.guild.id,
            MemberLevel.level >= min_lvl,
        )
        ids = set((await ctx.session.execute(stmt)).scalars().all())
        targets = [m for m in ctx.guild.members if m.id in ids]

    updated = 0
    for member in targets:
        has = role in member.roles
        if args.action == "add" and not has:
            await member.add_roles(role, reason="Bulk operator action")
            updated += 1
        elif args.action == "remove" and has:
            await member.remove_roles(role, reason="Bulk operator action")
            updated += 1
    return ToolResult(True, f"Bulk {args.action} `@{role.name}` applied to {updated} members.")


async def handle_set_nickname(ctx: ExecutionContext, args: SetNicknameArgs) -> ToolResult:
    member = resolve_member(ctx.guild, args.user_id_or_name)
    if member is None:
        return ToolResult(False, f"Member `{args.user_id_or_name}` not found.")
    await member.edit(nick=args.nickname or None, reason=f"Operator nick by {ctx.actor.display_name}")
    return ToolResult(True, f"Updated nickname for {member.name}.")


async def handle_create_role_menu(ctx: ExecutionContext, args: CreateRoleMenuArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if not isinstance(ch, discord.TextChannel):
        return ToolResult(False, f"Text channel `{args.channel_name_or_id}` not found.")
    roles = [r for ref in args.role_names_or_ids if (r := resolve_role(ctx.guild, ref)) is not None]
    if not roles:
        return ToolResult(False, "None of those roles exist in this server.")

    items = [{"role_id": r.id, "label": r.name} for r in roles]
    menu = RoleMenu(
        guild_id=ctx.guild.id,
        channel_id=ch.id,
        title=args.title,
        mode=args.mode,
        selection_type=args.selection_type,
        items_json=json.dumps(items),
    )
    ctx.session.add(menu)
    await ctx.session.flush()

    from src.modules.roles import build_role_menu_view  # lazy import avoids circular dependency

    view = build_role_menu_view(menu.id, items, args.mode, args.selection_type)
    msg = await ch.send(f"**{args.title}**", view=view)
    menu.message_id = msg.id
    await ctx.session.flush()
    return ToolResult(True, f"Posted {args.mode} role menu in <#{ch.id}> with {len(roles)} roles.")


async def handle_configure_verification_gate(
    ctx: ExecutionContext, args: ConfigureVerificationGateArgs
) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    verified = resolve_role(ctx.guild, args.verified_role_name_or_id)
    if not isinstance(ch, discord.TextChannel) or verified is None:
        return ToolResult(False, "Verify channel or verified role not found.")
    unverified = resolve_role(ctx.guild, args.unverified_role_name_or_id) if args.unverified_role_name_or_id else None

    from src.modules.roles import VerificationGateView

    view = VerificationGateView(
        verified_role_id=verified.id,
        unverified_role_id=unverified.id if unverified else None,
    )
    await ch.send(args.prompt_text, view=view)
    return ToolResult(True, f"Posted verification gate in <#{ch.id}> granting `@{verified.name}`.")


async def handle_send_message(ctx: ExecutionContext, args: SendMessageArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return ToolResult(False, f"Text channel `{args.channel_name_or_id}` not found.")
    msg = await ch.send(args.content)
    if args.pin:
        await msg.pin(reason="Operator pin")
    return ToolResult(True, f"Sent message to <#{ch.id}>.")


async def handle_send_components_v2_card(ctx: ExecutionContext, args: SendComponentsV2CardArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return ToolResult(False, f"Text channel `{args.channel_name_or_id}` not found.")
    view = discord.ui.LayoutView()
    view.add_item(
        discord.ui.Container(
            discord.ui.TextDisplay(f"## {args.title}"),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(args.body),
            accent_colour=_parse_color(args.accent_hex),
        )
    )
    await ch.send(view=view)
    return ToolResult(True, f"Sent Components V2 card to <#{ch.id}>.")


async def handle_edit_bot_message(ctx: ExecutionContext, args: EditBotMessageArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found.")
    msg = await ch.fetch_message(int(args.message_id))
    if msg.author.id != ctx.bot_member.id:
        return ToolResult(False, "I can only edit messages I sent myself.")
    await msg.edit(content=args.new_content)
    return ToolResult(True, f"Edited message `{msg.id}`.")


async def handle_pin_or_unpin_message(ctx: ExecutionContext, args: PinOrUnpinMessageArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found.")
    msg = await ch.fetch_message(int(args.message_id))
    if args.pin:
        await msg.pin()
    else:
        await msg.unpin()
    return ToolResult(True, f"{'Pinned' if args.pin else 'Unpinned'} message `{msg.id}`.")


async def handle_create_native_poll(ctx: ExecutionContext, args: CreateNativePollArgs) -> ToolResult:
    ch = resolve_channel(ctx.guild, args.channel_name_or_id)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return ToolResult(False, f"Channel `{args.channel_name_or_id}` not found.")
    poll = discord.Poll(
        question=args.question,
        duration=timedelta(hours=args.duration_hours),
        multiple=args.allow_multiselect,
    )
    for opt in args.options:
        poll.add_answer(text=opt[:55])
    await ch.send(poll=poll)
    return ToolResult(True, f"Created native poll in <#{ch.id}>.")


ROLE_AND_MSG_HANDLERS: dict[str, ToolHandler] = {
    "create_role": handle_create_role,  # type: ignore[dict-item]
    "edit_role": handle_edit_role,  # type: ignore[dict-item]
    "delete_role": handle_delete_role,  # type: ignore[dict-item]
    "reorder_roles": handle_reorder_roles,  # type: ignore[dict-item]
    "assign_role": handle_assign_role,  # type: ignore[dict-item]
    "remove_role": handle_remove_role,  # type: ignore[dict-item]
    "bulk_role_action": handle_bulk_role_action,  # type: ignore[dict-item]
    "set_nickname": handle_set_nickname,  # type: ignore[dict-item]
    "create_role_menu": handle_create_role_menu,  # type: ignore[dict-item]
    "configure_verification_gate": handle_configure_verification_gate,  # type: ignore[dict-item]
    "send_message": handle_send_message,  # type: ignore[dict-item]
    "send_components_v2_card": handle_send_components_v2_card,  # type: ignore[dict-item]
    "edit_bot_message": handle_edit_bot_message,  # type: ignore[dict-item]
    "pin_or_unpin_message": handle_pin_or_unpin_message,  # type: ignore[dict-item]
    "create_native_poll": handle_create_native_poll,  # type: ignore[dict-item]
}
