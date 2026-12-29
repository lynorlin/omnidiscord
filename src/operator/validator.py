"""Pre-flight validator: validates Zod/Pydantic args, Discord perms, and role hierarchy."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import discord
from pydantic import BaseModel, ValidationError

from src.ai.provider import ToolCallRequest
from src.operator.schemas import TOOL_MAP, RiskLevel
from src.utils.permissions import can_actor_moderate_member, can_bot_manage_role


@dataclass(slots=True)
class ValidatedStep:
    tool_name: str
    args: BaseModel
    risk: RiskLevel
    description: str
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ValidationReport:
    valid: bool
    steps: list[ValidatedStep] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    has_destructive: bool = False


def _normalize_label(text: str) -> str:
    """Strip emojis/decorative separators like '📜┃' or '·' for clean fuzzy name resolution."""
    ascii_ish = re.sub(r"[^\w\s-]", " ", text.lower())
    return re.sub(r"[\s_-]+", " ", ascii_ish).strip()


def resolve_role(guild: discord.Guild, name_or_id: str) -> discord.Role | None:
    cleaned = name_or_id.strip().lstrip("@").strip("<&>")
    if cleaned.isdigit():
        role = guild.get_role(int(cleaned))
        if role is not None:
            return role
    lowered = cleaned.lower()
    for role in guild.roles:
        if role.name.lower() == lowered:
            return role
    norm = _normalize_label(cleaned)
    if norm:
        for role in guild.roles:
            if _normalize_label(role.name) == norm:
                return role
        matches = [r for r in guild.roles if norm in _normalize_label(r.name)]
        if len(matches) == 1:
            return matches[0]
    return None


def resolve_channel(guild: discord.Guild, name_or_id: str) -> discord.abc.GuildChannel | None:
    cleaned = name_or_id.strip().lstrip("#").strip("<#>")
    if cleaned.isdigit():
        ch = guild.get_channel(int(cleaned))
        if ch is not None:
            return ch
    lowered = cleaned.lower()
    for ch in guild.channels:
        if ch.name.lower() == lowered:
            return ch
    norm = _normalize_label(cleaned)
    if norm:
        for ch in guild.channels:
            if _normalize_label(ch.name) == norm:
                return ch
        matches = [ch for ch in guild.channels if norm in _normalize_label(ch.name)]
        if len(matches) == 1:
            return matches[0]
        # If multiple match (e.g. a category and a channel), prefer exact prefix match
        prefix_matches = [ch for ch in matches if _normalize_label(ch.name).startswith(norm)]
        if len(prefix_matches) == 1:
            return prefix_matches[0]
    return None


def resolve_member(guild: discord.Guild, id_or_name: str) -> discord.Member | None:
    cleaned = id_or_name.strip().strip("<@!>")
    if cleaned.isdigit():
        m = guild.get_member(int(cleaned))
        if m is not None:
            return m
    lowered = cleaned.lower()
    for m in guild.members:
        if m.name.lower() == lowered or m.display_name.lower() == lowered:
            return m
    return None


def validate_tool_calls(
    guild: discord.Guild | None,
    bot_member: discord.Member | None,
    tool_calls: list[ToolCallRequest],
    *,
    actor: discord.Member | None = None,
) -> ValidationReport:
    """Validate tool schemas, required Discord permissions, and bot + actor role hierarchy pre-flight."""
    report = ValidationReport(valid=True)
    if not tool_calls:
        report.valid = False
        report.errors.append("No actionable steps were generated.")
        return report

    for idx, call in enumerate(tool_calls, start=1):
        spec = TOOL_MAP.get(call.name)
        if spec is None:
            report.valid = False
            report.errors.append(f"Step {idx}: Unknown tool `{call.name}`.")
            continue

        try:
            parsed = spec.schema.model_validate(call.arguments)
        except ValidationError as exc:
            report.valid = False
            report.errors.append(f"Step {idx} (`{call.name}`): Invalid arguments — {exc.errors()[0]['msg']}.")
            continue

        step_warnings: list[str] = []
        if guild is not None and bot_member is not None:
            perms = bot_member.guild_permissions
            if not perms.administrator:
                missing = [p for p in spec.required_perms if not getattr(perms, p, False)]
                if missing:
                    report.valid = False
                    report.errors.append(
                        f"Step {idx} (`{call.name}`): Bot is missing Discord permissions `{', '.join(missing)}`."
                    )
                    continue

            # Hierarchy pre-flight check on existing role targets (both bot and calling admin)
            role_ref: Any = getattr(parsed, "role_name_or_id", None)
            if isinstance(role_ref, str):
                target_role = resolve_role(guild, role_ref)
                if target_role is not None:
                    ok, msg = can_bot_manage_role(bot_member, target_role)
                    if not ok:
                        report.valid = False
                        report.errors.append(f"Step {idx} (`{call.name}`): {msg}")
                        continue
                    if (
                        actor is not None
                        and actor.id != guild.owner_id
                        and target_role.position >= actor.top_role.position
                    ):
                        report.valid = False
                        report.errors.append(
                            f"Step {idx} (`{call.name}`): Role `@{target_role.name}` is at or above your highest role."
                        )
                        continue

            # Prevent privilege escalation via Administrator permission grant unless caller owns server or holds Admin
            if actor is not None and actor.id != guild.owner_id and not actor.guild_permissions.administrator:
                granted = [str(p).lower() for p in (getattr(parsed, "grant_permissions", None) or getattr(parsed, "permissions", None) or [])]
                if "administrator" in granted:
                    report.valid = False
                    report.errors.append(
                        f"Step {idx} (`{call.name}`): Only the Server Owner or an Administrator can grant `Administrator`."
                    )
                    continue

            # Actor moderation hierarchy pre-flight check
            if actor is not None and spec.name in ("warn_member", "timeout_member", "kick_member", "ban_member"):
                mem_ref = getattr(parsed, "user_id_or_mention", None)
                if isinstance(mem_ref, str):
                    target_mem = resolve_member(guild, mem_ref)
                    if target_mem is not None:
                        m_ok, m_msg = can_actor_moderate_member(actor, target_mem)
                        if not m_ok:
                            report.valid = False
                            report.errors.append(f"Step {idx} (`{call.name}`): {m_msg}")
                            continue

        if spec.risk == "DESTRUCTIVE":
            report.has_destructive = True
            step_warnings.append("Destructive action — snapshot will be saved first.")

        report.steps.append(
            ValidatedStep(
                tool_name=spec.name,
                args=parsed,
                risk=spec.risk,
                description=spec.description,
                warnings=step_warnings,
            )
        )
        report.warnings.extend(step_warnings)

    return report
