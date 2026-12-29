"""Event-driven Trigger -> Condition -> Chained Actions workflow evaluator."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import discord
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import EconomyAccount, MemberLevel, ServerWorkflow, WorkflowRun
from src.db.repository import get_or_create_guild, is_module_enabled
from src.operator.validator import resolve_role

VALID_TRIGGERS: frozenset[str] = frozenset(
    {
        "member_join",
        "member_leave",
        "member_boost",
        "message_received",
        "reaction_added",
        "level_up",
        "voice_join",
        "voice_leave",
        "ticket_opened",
        "raid_detected",
        "channel_idle",
        "voice_message_sent",
        "quest_completed",
        "game_won",
        "schedule_cron",
        "incoming_webhook",
    }
)


@dataclass(slots=True)
class WorkflowContext:
    guild: discord.Guild
    trigger_type: str
    member: discord.Member | None = None
    channel: discord.abc.GuildChannel | discord.Thread | discord.abc.Messageable | None = None
    message: discord.Message | None = None
    member_level: int = 0
    idle_minutes: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


def _render_vars(template: str, ctx: WorkflowContext) -> str:
    mention = ctx.member.mention if ctx.member else "someone"
    user_name = ctx.member.display_name if ctx.member else "someone"
    return (
        template.replace("{mention}", mention)
        .replace("{user}", user_name)
        .replace("{server}", ctx.guild.name)
        .replace("{level}", str(ctx.member_level))
    )


def evaluate_conditions(conditions: list[dict[str, Any]], ctx: WorkflowContext) -> bool:
    """Evaluate AND-chained workflow conditions."""
    now = datetime.now(UTC)
    for cond in conditions:
        ctype = str(cond.get("type", ""))
        if ctype == "has_role":
            if ctx.member is None:
                return False
            role = resolve_role(ctx.guild, str(cond.get("role", "")))
            if role is None or role not in ctx.member.roles:
                return False
        elif ctype == "missing_role":
            if ctx.member is None:
                return False
            role = resolve_role(ctx.guild, str(cond.get("role", "")))
            if role is not None and role in ctx.member.roles:
                return False
        elif ctype == "in_channel":
            if ctx.channel is None:
                return False
            target = str(cond.get("name", "")).lower().lstrip("#")
            cid = cond.get("channel_id")
            ch_id = getattr(ctx.channel, "id", None)
            ch_name = str(getattr(ctx.channel, "name", "")).lower()
            if cid and ch_id != int(cid):
                return False
            if target and target not in ch_name:
                return False
        elif ctype == "account_age_days":
            if ctx.member is None:
                return False
            age_days = (now - ctx.member.created_at).days
            if "lt" in cond and not (age_days < int(cond["lt"])):
                return False
            if "gte" in cond and not (age_days >= int(cond["gte"])):
                return False
        elif ctype == "member_level":
            if "gte" in cond and not (ctx.member_level >= int(cond["gte"])):
                return False
            if "lt" in cond and not (ctx.member_level < int(cond["lt"])):
                return False
        elif ctype == "message_matches_regex":
            if ctx.message is None:
                return False
            pat = str(cond.get("pattern", ""))
            if not pat or not re.search(pat, ctx.message.content, flags=re.IGNORECASE):
                return False
        elif ctype == "idle_minutes_gte":
            if ctx.idle_minutes < int(cond.get("minutes", 60)):
                return False
        elif ctype == "time_window":
            start_h = int(cond.get("start_hour_utc", 0))
            end_h = int(cond.get("end_hour_utc", 23))
            if not (start_h <= now.hour <= end_h):
                return False
    return True


class WorkflowEngine:
    """Executes matching guild workflows safely on Discord events."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot

    async def dispatch(self, session: AsyncSession, ctx: WorkflowContext) -> int:
        if not await is_module_enabled(session, ctx.guild.id, "workflows"):
            return 0

        stmt = select(ServerWorkflow).where(
            ServerWorkflow.guild_id == ctx.guild.id,
            ServerWorkflow.trigger_type == ctx.trigger_type,
            ServerWorkflow.enabled.is_(True),
        )
        workflows = list((await session.execute(stmt)).scalars().all())
        executed_count = 0
        now = datetime.now(UTC)

        for wf in workflows:
            if wf.cooldown_sec > 0 and wf.last_run_at is not None:
                last = wf.last_run_at if wf.last_run_at.tzinfo else wf.last_run_at.replace(tzinfo=UTC)
                if (now - last).total_seconds() < wf.cooldown_sec:
                    continue
            try:
                conditions = json.loads(wf.conditions_json or "[]")
                actions = json.loads(wf.actions_json or "[]")
            except ValueError:
                continue

            if not evaluate_conditions(conditions, ctx):
                continue

            status = "executed"
            details: list[str] = []
            for act in actions:
                msg = await self._run_action(session, act, ctx)
                details.append(msg)
                if msg.startswith("ERR:"):
                    status = "partial_error"

            wf.last_run_at = now
            session.add(
                WorkflowRun(
                    workflow_id=wf.id,
                    guild_id=ctx.guild.id,
                    trigger_user_id=ctx.member.id if ctx.member else None,
                    status=status,
                    details_json=json.dumps(details),
                )
            )
            executed_count += 1

        await session.flush()
        return executed_count

    async def _run_action(self, session: AsyncSession, act: dict[str, Any], ctx: WorkflowContext) -> str:
        atype = str(act.get("type", ""))
        try:
            if atype == "add_role" and ctx.member:
                role = resolve_role(ctx.guild, str(act.get("role", "")))
                if role:
                    await ctx.member.add_roles(role, reason="Workflow action")
                    return f"added @{role.name}"
            elif atype == "remove_role" and ctx.member:
                role = resolve_role(ctx.guild, str(act.get("role", "")))
                if role:
                    await ctx.member.remove_roles(role, reason="Workflow action")
                    return f"removed @{role.name}"
            elif atype == "send_message":
                target = ctx.channel
                if act.get("channel_id"):
                    target = ctx.guild.get_channel(int(act["channel_id"]))  # type: ignore[assignment]
                if isinstance(target, (discord.TextChannel, discord.Thread)):
                    await target.send(_render_vars(str(act.get("text", "")), ctx))
                    return "sent message"
            elif atype == "send_dm" and ctx.member:
                await ctx.member.send(_render_vars(str(act.get("text", "")), ctx))
                return "sent dm"
            elif atype == "create_thread" and ctx.message:
                await ctx.message.create_thread(name=str(act.get("name", "Discussion"))[:100])
                return "created thread"
            elif atype == "create_private_channel" and ctx.member:
                overwrites = {
                    ctx.guild.default_role: discord.PermissionOverwrite(view_channel=False),
                    ctx.member: discord.PermissionOverwrite(view_channel=True, send_messages=True),
                }
                await ctx.guild.create_text_channel(
                    name=f"private-{ctx.member.name[:20]}",
                    overwrites=overwrites,
                )
                return "created private channel"
            elif atype == "award_xp" and ctx.member:
                row = await session.get(MemberLevel, (ctx.guild.id, ctx.member.id))
                if row is None:
                    row = MemberLevel(guild_id=ctx.guild.id, user_id=ctx.member.id, total_xp=0)
                    session.add(row)
                row.total_xp = (row.total_xp or 0) + int(act.get("amount", 50))
                return f"awarded {act.get('amount', 50)} xp"
            elif atype == "award_coins" and ctx.member:
                acc = await session.get(EconomyAccount, (ctx.guild.id, ctx.member.id))
                if acc is None:
                    acc = EconomyAccount(guild_id=ctx.guild.id, user_id=ctx.member.id, wallet=0, bank=0)
                    session.add(acc)
                acc.wallet = (acc.wallet or 0) + int(act.get("amount", 50))
                return f"awarded {act.get('amount', 50)} coins"
            elif atype == "timeout_member" and ctx.member:
                mins = int(act.get("minutes", 10))
                await ctx.member.timeout(discord.utils.utcnow() + timedelta(minutes=mins))
                return f"timed out {mins}m"
            elif atype == "delete_message" and ctx.message:
                await ctx.message.delete()
                return "deleted message"
            elif atype == "add_reaction" and ctx.message:
                await ctx.message.add_reaction(str(act.get("emoji", "👍")))
                return "added reaction"
            elif atype == "pin_message" and ctx.message:
                await ctx.message.pin()
                return "pinned message"
            elif atype == "notify_staff":
                gcfg = await get_or_create_guild(session, ctx.guild.id)
                ch_id = gcfg.mod_log_channel_id or gcfg.audit_log_channel_id
                ch = ctx.guild.get_channel(ch_id) if ch_id else None
                if isinstance(ch, discord.TextChannel):
                    await ch.send(_render_vars(str(act.get("text", "Workflow alert.")), ctx))
                    return "notified staff"
            elif atype == "start_native_poll" and isinstance(ctx.channel, discord.TextChannel):
                poll = discord.Poll(question=str(act.get("question", "Quick poll?")), duration=timedelta(hours=12))
                for opt in act.get("options", ["Yes", "No"])[:10]:
                    poll.add_answer(text=str(opt)[:55])
                await ctx.channel.send(poll=poll)
                return "started poll"
            elif atype == "drop_mystery_crate" and isinstance(ctx.channel, discord.TextChannel):
                from src.modules.economy_rpg import MysteryCrateView

                view = MysteryCrateView(
                    coin_reward=int(act.get("coin_reward", 120)),
                    xp_reward=int(act.get("xp_reward", 80)),
                    session_maker=self.bot.db.session,
                )
                await ctx.channel.send("**Mystery Supply Crate Dropped!** Click fast to claim it.", view=view)
                return "dropped mystery crate"
            elif atype == "run_auto_slowmode" and isinstance(ctx.channel, discord.TextChannel):
                await ctx.channel.edit(slowmode_delay=int(act.get("seconds", 5)))
                return "enabled slowmode"
            elif atype == "speak_in_vc" and ctx.member and ctx.member.voice and ctx.member.voice.channel:
                from src.modules.speech import speak_text_in_channel

                text = _render_vars(str(act.get("text") or (ctx.message.content if ctx.message else "Hello!")), ctx)
                await speak_text_in_channel(ctx.member.voice.channel, text)
                return "spoke in vc"
            elif atype == "transcribe_audio" and ctx.message and ctx.message.attachments:
                from src.modules.speech import transcribe_audio_attachment

                transcript = await transcribe_audio_attachment(ctx.message.attachments[0], self.bot.settings)
                if transcript:
                    await ctx.message.reply(f"**Voice note:** {transcript}", mention_author=False)
                return "transcribed audio"
            elif atype == "spawn_mini_game" and isinstance(ctx.channel, discord.TextChannel):
                from src.modules.games import TriviaPromptView

                await ctx.channel.send("Quick trivia drop!", view=TriviaPromptView())
                return "spawned mini game"
        except Exception as exc:
            return f"ERR:{atype}:{exc}"
        return f"skipped:{atype}"
