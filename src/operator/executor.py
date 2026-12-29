"""Sequential, rate-limit-safe AI Operator executor & Components V2 preview UI."""

from __future__ import annotations

import asyncio
import json

import discord

from src.db.models import OperatorAuditLog
from src.operator.snapshot import save_snapshot, update_snapshot_created_ids
from src.operator.tools import TOOL_HANDLERS, ExecutionContext
from src.operator.validator import ValidatedStep, ValidationReport


async def execute_validated_plan(
    ctx: ExecutionContext,
    audit_log_id: int | None,
    prompt_text: str,
    report: ValidationReport,
) -> list[str]:
    """Capture pre-execution snapshot, run steps sequentially, and update audit logs."""
    snap = await save_snapshot(
        ctx.session,
        ctx.guild,
        snapshot_type="pre_operator",
        label=prompt_text[:100],
        audit_log_id=audit_log_id,
    )

    lines: list[str] = []
    all_ok = True
    for idx, step in enumerate(report.steps, start=1):
        handler = TOOL_HANDLERS.get(step.tool_name)
        if handler is None:
            all_ok = False
            lines.append(f"{idx}. [FAIL] `{step.tool_name}`: Handler missing.")
            continue
        try:
            res = await handler(ctx, step.args)
            tag = "OK" if res.ok else "FAIL"
            if not res.ok:
                all_ok = False
            lines.append(f"{idx}. [{tag}] {res.message}")
        except discord.HTTPException as exc:
            all_ok = False
            lines.append(f"{idx}. [FAIL] `{step.tool_name}`: Discord rejected it (`{exc.text or exc.status}`).")
        except Exception as exc:
            all_ok = False
            lines.append(f"{idx}. [FAIL] `{step.tool_name}`: {exc}")
        await asyncio.sleep(0.25)

    await update_snapshot_created_ids(
        ctx.session,
        snap.id,
        ctx.created_channel_ids,
        ctx.created_role_ids,
    )

    if audit_log_id is not None:
        log = await ctx.session.get(OperatorAuditLog, audit_log_id)
        if log is not None:
            log.status = "executed" if all_ok else "partial_or_failed"
            log.execution_results_json = json.dumps(lines)
            log.snapshot_id = snap.id
            await ctx.session.flush()

    return lines


def _format_step_preview(idx: int, step: ValidatedStep) -> str:
    args_dict = step.args.model_dump(exclude_none=True)
    compact = ", ".join(f"{k}={v}" for k, v in list(args_dict.items())[:4])
    badge = "[DESTRUCTIVE]" if step.risk == "DESTRUCTIVE" else f"[{step.risk}]"
    return f"`{idx}.` {badge} **{step.tool_name}** ({compact})"


class OperatorPreviewView(discord.ui.LayoutView):
    """Components V2 interactive preview with single-actor-locked Run / Dry-Run / Cancel."""

    def __init__(
        self,
        *,
        bot,
        requester_id: int,
        guild_id: int,
        prompt_text: str,
        summary: str,
        report: ValidationReport,
        audit_log_id: int | None,
    ) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.requester_id = requester_id
        self.guild_id = guild_id
        self.prompt_text = prompt_text
        self.summary = summary
        self.report = report
        self.audit_log_id = audit_log_id

        step_lines = "\n".join(_format_step_preview(i, s) for i, s in enumerate(report.steps, start=1))
        warn_block = (
            "\n\n**Warnings:**\n" + "\n".join(f"- {w}" for w in report.warnings[:5])
            if report.warnings
            else ""
        )

        self.status_display = discord.ui.TextDisplay(
            f"### Plan Preview\n{summary}\n\n{step_lines}{warn_block}"
        )
        self.run_btn = discord.ui.Button(
            label="Run Plan",
            style=discord.ButtonStyle.danger if report.has_destructive else discord.ButtonStyle.success,
        )
        self.dry_btn = discord.ui.Button(label="Dry-Run Details", style=discord.ButtonStyle.secondary)
        self.cancel_btn = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)

        self.run_btn.callback = self._on_run  # type: ignore[method-assign]
        self.dry_btn.callback = self._on_dry_run  # type: ignore[method-assign]
        self.cancel_btn.callback = self._on_cancel  # type: ignore[method-assign]

        self.add_item(
            discord.ui.Container(
                self.status_display,
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.ActionRow(self.run_btn, self.dry_btn, self.cancel_btn),
                accent_colour=discord.Colour.red() if report.has_destructive else discord.Colour.blurple(),
            )
        )

    async def _guard_actor(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message(
                "Only the admin who asked for this plan can run or cancel it.",
                ephemeral=True,
            )
            return False
        return True

    async def _on_run(self, interaction: discord.Interaction) -> None:
        if not await self._guard_actor(interaction):
            return
        assert interaction.guild is not None
        assert isinstance(interaction.user, discord.Member)
        bot_member = interaction.guild.me
        if bot_member is None:
            await interaction.response.send_message("Bot member missing from guild cache.", ephemeral=True)
            return

        self.run_btn.disabled = True
        self.dry_btn.disabled = True
        self.cancel_btn.disabled = True
        self.status_display.content = "Running plan now..."
        await interaction.response.edit_message(view=self)

        async with self.bot.db.session() as session:
            ctx = ExecutionContext(
                guild=interaction.guild,
                actor=interaction.user,
                bot_member=bot_member,
                session=session,
                bot=self.bot,
            )
            results = await execute_validated_plan(ctx, self.audit_log_id, self.prompt_text, self.report)

        result_text = "\n".join(results)
        self.status_display.content = f"### Done\n{result_text}\n\nNeed to revert? Run `/undo`."
        await interaction.edit_original_response(view=self)

    async def _on_dry_run(self, interaction: discord.Interaction) -> None:
        if not await self._guard_actor(interaction):
            return
        payload = [
            {"tool": s.tool_name, "risk": s.risk, "args": s.args.model_dump(exclude_none=True)}
            for s in self.report.steps
        ]
        pretty = json.dumps(payload, indent=2)[:1800]
        await interaction.response.send_message(f"```json\n{pretty}\n```", ephemeral=True)

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        if not await self._guard_actor(interaction):
            return
        self.run_btn.disabled = True
        self.dry_btn.disabled = True
        self.cancel_btn.disabled = True
        self.status_display.content = "Cancelled — nothing in your server was touched."
        if self.audit_log_id is not None:
            async with self.bot.db.session() as session:
                log = await session.get(OperatorAuditLog, self.audit_log_id)
                if log is not None:
                    log.status = "cancelled"
        await interaction.response.edit_message(view=self)
