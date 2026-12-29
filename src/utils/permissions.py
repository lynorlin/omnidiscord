"""Discord permission bitfield & role hierarchy helpers."""

from __future__ import annotations

import discord


def can_bot_manage_role(bot_member: discord.Member, target_role: discord.Role) -> tuple[bool, str]:
    """Check Discord permission + role hierarchy before editing/assigning a role."""
    if target_role.managed:
        return False, f"Role `@{target_role.name}` is managed by an integration/bot and cannot be edited."
    if target_role.is_default():
        return False, "`@everyone` cannot be assigned or deleted as a role."
    if not bot_member.guild_permissions.manage_roles and not bot_member.guild_permissions.administrator:
        return False, "I need the `Manage Roles` permission first."
    if bot_member.top_role.position <= target_role.position:
        return (
            False,
            f"Role `@{target_role.name}` (pos {target_role.position}) is at or above my highest role "
            f"`@{bot_member.top_role.name}` (pos {bot_member.top_role.position}). Drag my role higher in Server Settings.",
        )
    return True, "ok"


def can_bot_moderate_member(bot_member: discord.Member, target: discord.Member) -> tuple[bool, str]:
    """Check whether Discord hierarchy allows timing out, kicking, or banning target."""
    if target.id == bot_member.guild.owner_id:
        return False, "Discord forbids any bot from moderating the Server Owner."
    if target.id == bot_member.id:
        return False, "I can't moderate myself."
    if bot_member.top_role.position <= target.top_role.position:
        return (
            False,
            f"`{target.display_name}`'s highest role (`@{target.top_role.name}`) is above or equal to mine.",
        )
    return True, "ok"


def can_actor_moderate_member(actor: discord.Member, target: discord.Member) -> tuple[bool, str]:
    """Ensure only the server owner or a moderator strictly above the target's top role can moderate them."""
    if target.id == actor.id:
        return False, "You can't moderate yourself."
    if actor.id == actor.guild.owner_id:
        return True, "ok"
    if target.id == actor.guild.owner_id:
        return False, "Only the Server Owner sits above the Server Owner."
    if actor.top_role.position <= target.top_role.position:
        return (
            False,
            f"You can only moderate members whose highest role sits **below** yours (`@{target.top_role.name}` is equal to or above `@{actor.top_role.name}`).",
        )
    return True, "ok"


def explain_channel_permissions(
    member: discord.Member,
    channel: discord.abc.GuildChannel,
) -> tuple[discord.Permissions, list[str]]:
    """Compute effective permissions and return human-readable resolution steps."""
    reasons: list[str] = []
    base = member.guild_permissions
    if base.administrator:
        reasons.append("Member holds `Administrator`, which grants every permission and bypasses channel denies.")
        return discord.Permissions.all(), reasons

    reasons.append(f"Base guild roles grant `value={base.value}` (top role `@{member.top_role.name}`).")
    everyone_ow = channel.overwrites_for(member.guild.default_role)
    if not everyone_ow.is_empty():
        reasons.append("Channel applies `@everyone` permission overwrites.")

    for role in sorted(member.roles, key=lambda r: r.position):
        if role.is_default():
            continue
        ow = channel.overwrites_for(role)
        if not ow.is_empty():
            reasons.append(f"Role overwrite applied for `@{role.name}`.")

    member_ow = channel.overwrites_for(member)
    if not member_ow.is_empty():
        reasons.append("Direct member-specific overwrite applied on this channel.")

    effective = channel.permissions_for(member)
    return effective, reasons
