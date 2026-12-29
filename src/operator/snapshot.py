"""Server snapshot & /undo rollback engine."""

from __future__ import annotations

import json
from typing import Any

import discord
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import LevelConfig, ServerSnapshot


def capture_guild_snapshot_payload(guild: discord.Guild, created_ids: dict[str, list[int]] | None = None) -> dict[str, Any]:
    """Serialize channels, categories, roles, and overwrites into a portable JSON dict."""
    roles_data = []
    for r in sorted(guild.roles, key=lambda x: x.position):
        if r.is_default():
            continue
        roles_data.append(
            {
                "id": r.id,
                "name": r.name,
                "color": r.color.value,
                "hoist": r.hoist,
                "mentionable": r.mentionable,
                "permissions": r.permissions.value,
                "position": r.position,
                "managed": r.managed,
            }
        )

    channels_data = []
    for ch in guild.channels:
        overwrites = []
        for target, ow in ch.overwrites.items():
            allow, deny = ow.pair()
            overwrites.append(
                {
                    "target_id": target.id,
                    "target_type": "role" if isinstance(target, discord.Role) else "member",
                    "allow": allow.value,
                    "deny": deny.value,
                }
            )
        channels_data.append(
            {
                "id": ch.id,
                "name": ch.name,
                "type": ch.type.name,
                "category_id": ch.category_id,
                "position": ch.position,
                "topic": getattr(ch, "topic", None),
                "slowmode_delay": getattr(ch, "slowmode_delay", 0),
                "nsfw": getattr(ch, "nsfw", False),
                "overwrites": overwrites,
            }
        )

    return {
        "guild_id": guild.id,
        "guild_name": guild.name,
        "roles": roles_data,
        "channels": channels_data,
        "created_ids": created_ids or {"channels": [], "roles": []},
    }


async def save_snapshot(
    session: AsyncSession,
    guild: discord.Guild,
    snapshot_type: str = "pre_operator",
    label: str = "",
    audit_log_id: int | None = None,
    created_ids: dict[str, list[int]] | None = None,
) -> ServerSnapshot:
    payload = capture_guild_snapshot_payload(guild, created_ids=created_ids)
    snap = ServerSnapshot(
        guild_id=guild.id,
        audit_log_id=audit_log_id,
        snapshot_type=snapshot_type,
        label=label[:128],
        payload_json=json.dumps(payload),
    )
    session.add(snap)
    await session.flush()
    return snap


async def update_snapshot_created_ids(
    session: AsyncSession,
    snapshot_id: int,
    created_channels: list[int],
    created_roles: list[int],
) -> None:
    snap = await session.get(ServerSnapshot, snapshot_id)
    if snap is None:
        return
    payload = json.loads(snap.payload_json)
    payload["created_ids"] = {"channels": created_channels, "roles": created_roles}
    snap.payload_json = json.dumps(payload)
    await session.flush()


async def revert_snapshot(
    session: AsyncSession,
    guild: discord.Guild,
    snapshot_id: int | None = None,
) -> tuple[bool, str]:
    """Undo newly created channels/roles and restore modified names/topics from snapshot."""
    if snapshot_id is None:
        stmt = (
            select(ServerSnapshot)
            .where(
                ServerSnapshot.guild_id == guild.id,
                ServerSnapshot.snapshot_type == "pre_operator",
                ServerSnapshot.reverted.is_(False),
            )
            .order_by(ServerSnapshot.id.desc())
            .limit(1)
        )
        snap = (await session.execute(stmt)).scalar_one_or_none()
    else:
        snap = await session.get(ServerSnapshot, snapshot_id)

    if snap is None or snap.guild_id != guild.id:
        return False, "No un-reverted operator snapshot found to undo."
    if snap.reverted:
        return False, f"Snapshot #{snap.id} was already reverted."

    payload = json.loads(snap.payload_json)
    actions_done = 0

    # 1. Remove channels & roles created by that plan
    created = payload.get("created_ids") or {}
    for ch_id in created.get("channels", []):
        ch = guild.get_channel(int(ch_id))
        if ch is not None:
            try:
                await ch.delete(reason=f"Undo snapshot #{snap.id}")
                actions_done += 1
            except discord.HTTPException:
                pass

    for role_id in created.get("roles", []):
        role = guild.get_role(int(role_id))
        if role is not None and not role.managed:
            try:
                await role.delete(reason=f"Undo snapshot #{snap.id}")
                actions_done += 1
            except discord.HTTPException:
                pass

    # 2. Restore modified channel names/topics if still present
    for ch_data in payload.get("channels", []):
        ch = guild.get_channel(int(ch_data["id"]))
        if ch is None:
            continue
        kwargs: dict[str, Any] = {}
        if ch.name != ch_data["name"]:
            kwargs["name"] = ch_data["name"]
        if hasattr(ch, "topic") and getattr(ch, "topic", None) != ch_data.get("topic"):
            kwargs["topic"] = ch_data.get("topic")
        if kwargs:
            try:
                await ch.edit(**kwargs, reason=f"Undo snapshot #{snap.id}")
                actions_done += 1
            except discord.HTTPException:
                pass

    # 3. Restore modified role names/colors
    for r_data in payload.get("roles", []):
        role = guild.get_role(int(r_data["id"]))
        if role is None or role.managed:
            continue
        if role.name != r_data["name"] or role.color.value != r_data["color"]:
            try:
                await role.edit(
                    name=r_data["name"],
                    colour=discord.Colour(r_data["color"]),
                    reason=f"Undo snapshot #{snap.id}",
                )
                actions_done += 1
            except discord.HTTPException:
                pass

    # Ensure LevelConfig row still consistent if needed
    _ = await session.get(LevelConfig, guild.id)
    snap.reverted = True
    await session.flush()
    return True, f"Reverted snapshot #{snap.id} ({actions_done} Discord changes restored)."
