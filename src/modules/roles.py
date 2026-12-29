"""Module #10: Interactive Button/Dropdown Role Menus & Member Verification Gate."""

from __future__ import annotations

import json

import discord
from discord import app_commands
from discord.ext import commands

from src.db.models import RoleMenu
from src.db.repository import is_module_enabled


async def _toggle_member_role(
    interaction: discord.Interaction,
    role_id: int,
    single_choice_pool: list[int] | None = None,
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return
    role = interaction.guild.get_role(role_id)
    if role is None:
        await interaction.response.send_message("That role no longer exists.", ephemeral=True)
        return
    if single_choice_pool:
        to_remove: list[discord.Role] = []
        for rid in single_choice_pool:
            if rid != role_id:
                cand = interaction.guild.get_role(rid)
                if cand is not None and cand in interaction.user.roles:
                    to_remove.append(cand)
        if to_remove:
            await interaction.user.remove_roles(*to_remove, reason="Single-choice role menu")
    if role in interaction.user.roles:
        await interaction.user.remove_roles(role, reason="Role menu toggle")
        await interaction.response.send_message(f"Removed `@{role.name}`.", ephemeral=True)
    else:
        await interaction.user.add_roles(role, reason="Role menu toggle")
        await interaction.response.send_message(f"Gave you `@{role.name}`.", ephemeral=True)


def build_role_menu_view(
    menu_id: int,
    items: list[dict],
    mode: str = "button",
    selection_type: str = "multi",
) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    pool = [int(i["role_id"]) for i in items] if selection_type == "single" else None

    if mode == "select":
        options = [discord.SelectOption(label=str(i["label"])[:100], value=str(i["role_id"])) for i in items[:25]]
        sel = discord.ui.Select(
            placeholder="Pick roles...",
            min_values=0,
            max_values=1 if selection_type == "single" else len(options),
            options=options,
            custom_id=f"role_menu_sel:{menu_id}",
        )

        async def _sel_cb(interaction: discord.Interaction) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                return
            chosen = {int(v) for v in sel.values}
            all_ids = [int(i["role_id"]) for i in items]
            for rid in all_ids:
                r = interaction.guild.get_role(rid)
                if r is None:
                    continue
                if rid in chosen and r not in interaction.user.roles:
                    await interaction.user.add_roles(r, reason="Role select menu")
                elif rid not in chosen and r in interaction.user.roles:
                    await interaction.user.remove_roles(r, reason="Role select menu")
            await interaction.response.send_message("Updated your roles!", ephemeral=True)

        sel.callback = _sel_cb  # type: ignore[method-assign]
        view.add_item(sel)
        return view

    for item in items[:25]:
        rid = int(item["role_id"])
        btn = discord.ui.Button(
            label=str(item["label"])[:80],
            style=discord.ButtonStyle.secondary,
            custom_id=f"role_menu_btn:{menu_id}:{rid}",
        )

        def _make_btn_cb(target_rid: int):
            async def _cb(interaction: discord.Interaction) -> None:
                await _toggle_member_role(interaction, target_rid, pool)
            return _cb

        btn.callback = _make_btn_cb(rid)  # type: ignore[method-assign]
        view.add_item(btn)
    return view


class VerificationGateView(discord.ui.View):
    def __init__(self, verified_role_id: int, unverified_role_id: int | None = None) -> None:
        super().__init__(timeout=None)
        self.verified_role_id = verified_role_id
        self.unverified_role_id = unverified_role_id

    @discord.ui.button(label="Verify Me", style=discord.ButtonStyle.success, custom_id="verify_gate_btn")
    async def verify_btn(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            return
        vrole = interaction.guild.get_role(self.verified_role_id)
        if vrole:
            await interaction.user.add_roles(vrole, reason="Verification gate")
        if self.unverified_role_id:
            urole = interaction.guild.get_role(self.unverified_role_id)
            if urole and urole in interaction.user.roles:
                await interaction.user.remove_roles(urole, reason="Verification gate")
        await interaction.response.send_message("Verified — welcome in!", ephemeral=True)


class RolesCog(commands.Cog):
    """Self-assignable button/dropdown role menus and verification gates."""

    def __init__(self, bot) -> None:
        self.bot = bot

    @app_commands.command(name="role-menu", description="Post a button or dropdown role menu in this channel.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_roles=True)
    @app_commands.checks.has_permissions(manage_roles=True)
    @app_commands.choices(
        mode=[app_commands.Choice(name="Buttons", value="button"), app_commands.Choice(name="Dropdown", value="select")],
        selection=[app_commands.Choice(name="Multi-select", value="multi"), app_commands.Choice(name="Single-choice", value="single")],
    )
    async def role_menu_cmd(
        self,
        interaction: discord.Interaction,
        title: str,
        role1: discord.Role,
        role2: discord.Role | None = None,
        role3: discord.Role | None = None,
        role4: discord.Role | None = None,
        mode: str = "button",
        selection: str = "multi",
    ) -> None:
        assert interaction.guild is not None
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        roles = [r for r in (role1, role2, role3, role4) if r is not None]
        items = [{"role_id": r.id, "label": r.name} for r in roles]
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, interaction.guild.id, "roles"):
                await interaction.response.send_message("Roles module is disabled in `/features`.", ephemeral=True)
                return
            menu = RoleMenu(
                guild_id=interaction.guild.id,
                channel_id=interaction.channel.id,
                title=title,
                mode=mode,
                selection_type=selection,
                items_json=json.dumps(items),
            )
            session.add(menu)
            await session.flush()
            menu_id = menu.id
        view = build_role_menu_view(menu_id, items, mode, selection)
        msg = await interaction.channel.send(f"**{title}**", view=view)
        async with self.bot.db.session() as session:
            m = await session.get(RoleMenu, menu_id)
            if m:
                m.message_id = msg.id
        await interaction.response.send_message("Posted role menu!", ephemeral=True)

    @app_commands.command(name="verify-gate", description="Post a 1-click Member Verification button in this channel.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_roles=True)
    @app_commands.checks.has_permissions(manage_roles=True)
    async def verify_gate_cmd(
        self,
        interaction: discord.Interaction,
        verified_role: discord.Role,
        unverified_role: discord.Role | None = None,
        message_text: str = "Click **Verify Me** below to unlock the rest of the server.",
    ) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        view = VerificationGateView(verified_role.id, unverified_role.id if unverified_role else None)
        await interaction.channel.send(message_text, view=view)
        await interaction.response.send_message("Verification gate posted!", ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(RolesCog(bot))
