"""Shared execution context & handler protocol for all 72 operator tools."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import discord
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(slots=True)
class ExecutionContext:
    guild: discord.Guild
    actor: discord.Member
    bot_member: discord.Member
    session: AsyncSession
    bot: Any
    created_channel_ids: list[int] = field(default_factory=list)
    created_role_ids: list[int] = field(default_factory=list)


@dataclass(slots=True)
class ToolResult:
    ok: bool
    message: str


ToolHandler = Callable[[ExecutionContext, BaseModel], Awaitable[ToolResult]]
