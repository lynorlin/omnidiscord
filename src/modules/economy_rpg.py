"""Module #5: Economy, Daily Quests, Idle RPG (Fish/Mine/Hunt/Pet/Craft/Adventure), Shop & Profile Badges."""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import select

from src.db.models import Achievement, DailyQuest, EconomyAccount, MemberLevel, RpgProfile, ShopItem
from src.db.repository import get_scoped_games_channel_id, is_module_enabled
from src.workflows import WorkflowContext

QUEST_TEMPLATES: tuple[tuple[str, str, int], ...] = (
    ("send_messages", "Send 10 messages in chat", 10),
    ("fish_or_mine", "Go fishing or mining 2 times", 2),
    ("play_game", "Play or win a mini-game", 1),
)


async def get_or_create_economy(session, guild_id: int, user_id: int) -> EconomyAccount:
    acc = await session.get(EconomyAccount, (guild_id, user_id))
    if acc is None:
        acc = EconomyAccount(guild_id=guild_id, user_id=user_id, wallet=0, bank=0, daily_streak=0)
        session.add(acc)
        await session.flush()
    return acc


async def get_or_create_rpg(session, guild_id: int, user_id: int) -> RpgProfile:
    prof = await session.get(RpgProfile, (guild_id, user_id))
    if prof is None:
        prof = RpgProfile(
            guild_id=guild_id, user_id=user_id, hp=100, power=10, pet_level=1,
            inventory_json="{}", wordle_streak=0, wordle_wins=0
        )
        session.add(prof)
        await session.flush()
    return prof


async def advance_quest(session, guild_id: int, user_id: int, quest_key: str, amount: int = 1) -> bool:
    day_iso = datetime.now(UTC).strftime("%Y-%m-%d")
    q = await session.get(DailyQuest, (guild_id, user_id, day_iso, quest_key))
    if q is None:
        target = next((t for k, _, t in QUEST_TEMPLATES if k == quest_key), 1)
        q = DailyQuest(
            guild_id=guild_id, user_id=user_id, day_iso=day_iso, quest_key=quest_key,
            progress=0, target=target, claimed=False
        )
        session.add(q)
    q.progress = min(q.target, (q.progress or 0) + amount)
    await session.flush()
    return q.progress >= q.target and not q.claimed


class MysteryCrateView(discord.ui.View):
    """First-come-first-served mystery supply crate drop for quiet/active servers."""

    def __init__(self, coin_reward: int, xp_reward: int, session_maker) -> None:
        super().__init__(timeout=600)
        self.coin_reward = coin_reward
        self.xp_reward = xp_reward
        self.session_maker = session_maker
        self.claimed = False

    @discord.ui.button(label="Claim Supply Crate", style=discord.ButtonStyle.success, emoji="📦")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.claimed or interaction.guild is None:
            await interaction.response.send_message("Already claimed!", ephemeral=True)
            return
        self.claimed = True
        button.disabled = True
        button.label = f"Claimed by {interaction.user.display_name}"
        async with self.session_maker() as session:
            acc = await get_or_create_economy(session, interaction.guild.id, interaction.user.id)
            acc.wallet += self.coin_reward
            lvl = await session.get(MemberLevel, (interaction.guild.id, interaction.user.id))
            if lvl is None:
                lvl = MemberLevel(guild_id=interaction.guild.id, user_id=interaction.user.id, total_xp=0, level=0)
                session.add(lvl)
            lvl.total_xp = (lvl.total_xp or 0) + self.xp_reward
        await interaction.response.edit_message(
            content=f"**Supply Crate Claimed!** {interaction.user.mention} grabbed `{self.coin_reward}` coins + `{self.xp_reward}` XP.",
            view=self,
        )


class DungeonAdventureView(discord.ui.View):
    """Quick 3-turn solo RPG dungeon encounter playable anytime."""

    def __init__(self, user_id: int, guild_id: int, session_maker) -> None:
        super().__init__(timeout=180)
        self.user_id = user_id
        self.guild_id = guild_id
        self.session_maker = session_maker
        self.turn = 1
        self.hp = 100
        self.loot_coins = 0

    async def _step(self, interaction: discord.Interaction, action: str) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Start your own run with `/adventure`!", ephemeral=True)
            return
        roll = random.randint(1, 20)
        if action == "strike":
            dmg = random.randint(5, 22) if roll < 10 else 0
            self.hp -= dmg
            found = random.randint(25, 80)
            self.loot_coins += found
            msg = f"Turn {self.turn}/3: You attacked! Found `{found}` coins" + (f" (took `{dmg}` dmg)." if dmg else " (clean dodge!).")
        else:
            healed = random.randint(10, 25)
            self.hp = min(100, self.hp + healed)
            found = random.randint(10, 35)
            self.loot_coins += found
            msg = f"Turn {self.turn}/3: Guarded & recovered `+{healed}` HP, pocketed `{found}` coins."

        self.turn += 1
        if self.hp <= 0 or self.turn > 3:
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            if self.hp <= 0:
                await interaction.response.edit_message(content=f"{msg}\n\nKnocked out! Escaped with nothing.", view=self)
                return
            async with self.session_maker() as session:
                acc = await get_or_create_economy(session, self.guild_id, self.user_id)
                acc.wallet += self.loot_coins
            await interaction.response.edit_message(
                content=f"{msg}\n\n**Dungeon Cleared!** Banked `{self.loot_coins}` coins (HP `{self.hp}/100`).",
                view=self,
            )
            return

        await interaction.response.edit_message(
            content=f"{msg}\nHP: `{self.hp}/100` · Loot Bag: `{self.loot_coins}` coins",
            view=self,
        )

    @discord.ui.button(label="Strike", style=discord.ButtonStyle.danger)
    async def strike(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._step(interaction, "strike")

    @discord.ui.button(label="Guard & Loot", style=discord.ButtonStyle.primary)
    async def guard(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._step(interaction, "guard")


class EconomyRpgCog(commands.Cog):
    """Economy, Daily Quests, Solo Idle RPG, Role Shop & Profile Badges."""

    def __init__(self, bot) -> None:
        self.bot = bot

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is None or interaction.command is None:
            return True
        if interaction.command.name in {"fish", "mine", "hunt", "adventure", "pet"}:
            async with self.bot.db.session() as session:
                ch_id = await get_scoped_games_channel_id(session, interaction.guild.id)
                if ch_id and interaction.channel_id != ch_id:
                    await interaction.response.send_message(
                        f"Head over to <#{ch_id}> for RPG & mini-games so main chat stays clean!",
                        ephemeral=True,
                    )
                    return False
        return True

    @app_commands.command(name="balance", description="Check your wallet and bank coin balance.")
    @app_commands.guild_only()
    async def balance_cmd(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        assert interaction.guild is not None
        target = member or interaction.user
        async with self.bot.db.session() as session:
            acc = await get_or_create_economy(session, interaction.guild.id, target.id)
        await interaction.response.send_message(
            f"**{target.display_name}** — Wallet: `{acc.wallet:,}` coins · Bank: `{acc.bank:,}` coins · Streak: `{acc.daily_streak}d`",
            ephemeral=True,
        )

    @app_commands.command(name="daily", description="Claim your daily coin reward and build your streak.")
    @app_commands.guild_only()
    async def daily_cmd(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        now = datetime.now(UTC)
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, interaction.guild.id, "economy_rpg"):
                await interaction.response.send_message("Economy & RPG is off in `/features`.", ephemeral=True)
                return
            acc = await get_or_create_economy(session, interaction.guild.id, interaction.user.id)
            if acc.last_daily_at is not None:
                last = acc.last_daily_at if acc.last_daily_at.tzinfo else acc.last_daily_at.replace(tzinfo=UTC)
                diff = now - last
                if diff < timedelta(hours=20):
                    rem = timedelta(hours=20) - diff
                    hrs = int(rem.total_seconds() // 3600)
                    mins = int((rem.total_seconds() % 3600) // 60)
                    await interaction.response.send_message(f"Already claimed today — next daily in `{hrs}h {mins}m`.", ephemeral=True)
                    return
                acc.daily_streak = acc.daily_streak + 1 if diff <= timedelta(hours=48) else 1
            else:
                acc.daily_streak = 1

            bonus = min(300, acc.daily_streak * 20)
            reward = 100 + bonus
            acc.wallet += reward
            acc.last_daily_at = now
        await interaction.response.send_message(f"Claimed **`+{reward}` coins**! Daily streak: `{acc.daily_streak}d`.")

    @app_commands.command(name="work", description="Do a quick shift for coins (30m cooldown).")
    @app_commands.guild_only()
    async def work_cmd(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        now = datetime.now(UTC)
        async with self.bot.db.session() as session:
            acc = await get_or_create_economy(session, interaction.guild.id, interaction.user.id)
            if acc.last_work_at is not None:
                last = acc.last_work_at if acc.last_work_at.tzinfo else acc.last_work_at.replace(tzinfo=UTC)
                if (now - last).total_seconds() < 1800:
                    await interaction.response.send_message("Take a breather — you can work again in a few minutes.", ephemeral=True)
                    return
            earned = random.randint(45, 115)
            acc.wallet += earned
            acc.last_work_at = now
        await interaction.response.send_message(f"Put in a shift and earned **`+{earned}` coins**.")

    @app_commands.command(name="transfer", description="Send coins from your wallet to another member.")
    @app_commands.guild_only()
    async def transfer_cmd(self, interaction: discord.Interaction, member: discord.Member, amount: int) -> None:
        assert interaction.guild is not None
        if amount <= 0 or member.bot or member.id == interaction.user.id:
            await interaction.response.send_message("Enter a positive amount and pick another human member.", ephemeral=True)
            return
        async with self.bot.db.session() as session:
            sender = await get_or_create_economy(session, interaction.guild.id, interaction.user.id)
            if sender.wallet < amount:
                await interaction.response.send_message("Not enough coins in your wallet.", ephemeral=True)
                return
            recv = await get_or_create_economy(session, interaction.guild.id, member.id)
            sender.wallet -= amount
            recv.wallet += amount
        await interaction.response.send_message(f"Sent `{amount:,}` coins to {member.mention}.")

    async def _gather_action(self, interaction: discord.Interaction, kind: str, loot_table: list[tuple[str, int]]) -> None:
        assert interaction.guild is not None
        item_name, value = random.choice(loot_table)
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, interaction.guild.id, "economy_rpg"):
                await interaction.response.send_message("Economy & RPG is off in `/features`.", ephemeral=True)
                return
            acc = await get_or_create_economy(session, interaction.guild.id, interaction.user.id)
            prof = await get_or_create_rpg(session, interaction.guild.id, interaction.user.id)
            inv = json.loads(prof.inventory_json or "{}")
            inv[item_name] = int(inv.get(item_name, 0)) + 1
            prof.inventory_json = json.dumps(inv)
            acc.wallet += value
            completed = await advance_quest(session, interaction.guild.id, interaction.user.id, "fish_or_mine", 1)
            if completed and isinstance(interaction.user, discord.Member):
                await self.bot.workflows.dispatch(
                    session,
                    WorkflowContext(guild=interaction.guild, trigger_type="quest_completed", member=interaction.user, channel=interaction.channel),
                )
        await interaction.response.send_message(f"**{kind}:** Caught/found `{item_name}` (`+{value}` coins)!")

    @app_commands.command(name="fish", description="Cast a line solo for rare fish and coins.")
    @app_commands.guild_only()
    async def fish_cmd(self, interaction: discord.Interaction) -> None:
        await self._gather_action(
            interaction,
            "Fishing",
            [("River Trout", 20), ("Golden Koi", 65), ("Old Boot", 5), ("Deepsea Leviathan Scale", 120)],
        )

    @app_commands.command(name="mine", description="Mine ores and gems when chat is quiet.")
    @app_commands.guild_only()
    async def mine_cmd(self, interaction: discord.Interaction) -> None:
        await self._gather_action(
            interaction,
            "Mining",
            [("Iron Ore", 22), ("Emerald Shard", 55), ("Diamond", 130), ("Coal Lump", 8)],
        )

    @app_commands.command(name="hunt", description="Go on a quick solo hunt for loot.")
    @app_commands.guild_only()
    async def hunt_cmd(self, interaction: discord.Interaction) -> None:
        await self._gather_action(
            interaction,
            "Hunting",
            [("Wolf Pelt", 30), ("Shadow Feather", 70), ("Ancient Relic", 140)],
        )

    @app_commands.command(name="pet", description="Adopt or feed your companion pet.")
    @app_commands.guild_only()
    async def pet_cmd(self, interaction: discord.Interaction, adopt_name: str | None = None) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            prof = await get_or_create_rpg(session, interaction.guild.id, interaction.user.id)
            if adopt_name:
                prof.pet_name = adopt_name[:40]
                await interaction.response.send_message(f"Adopted **{prof.pet_name}** (Level {prof.pet_level})!")
                return
            if not prof.pet_name:
                await interaction.response.send_message("No pet yet — adopt one with `/pet adopt_name:<name>`.", ephemeral=True)
                return
            prof.pet_level += 1
            prof.power += 2
        await interaction.response.send_message(f"Fed **{prof.pet_name}** — leveled up to `Lv.{prof.pet_level}` (Power `{prof.power}`)!")

    @app_commands.command(name="adventure", description="Run a fast 3-turn button dungeon adventure.")
    @app_commands.guild_only()
    async def adventure_cmd(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        view = DungeonAdventureView(interaction.user.id, interaction.guild.id, self.bot.db.session)
        await interaction.response.send_message("Entered the **Echo Dungeon** — HP `100/100`. Choose your move:", view=view)

    @app_commands.command(name="quests", description="Check and claim your daily solo quests.")
    @app_commands.guild_only()
    async def quests_cmd(self, interaction: discord.Interaction, claim: bool = False) -> None:
        assert interaction.guild is not None
        day_iso = datetime.now(UTC).strftime("%Y-%m-%d")
        async with self.bot.db.session() as session:
            lines = []
            reward_total = 0
            for qkey, desc, target in QUEST_TEMPLATES:
                q = await session.get(DailyQuest, (interaction.guild.id, interaction.user.id, day_iso, qkey))
                if q is None:
                    q = DailyQuest(guild_id=interaction.guild.id, user_id=interaction.user.id, day_iso=day_iso, quest_key=qkey, target=target)
                    session.add(q)
                if claim and q.progress >= q.target and not q.claimed:
                    q.claimed = True
                    reward_total += 120
                status = "CLAIMED" if q.claimed else ("READY" if q.progress >= q.target else f"{q.progress}/{q.target}")
                lines.append(f"• **{desc}** — `{status}`")
            if reward_total > 0:
                acc = await get_or_create_economy(session, interaction.guild.id, interaction.user.id)
                acc.wallet += reward_total
        extra = f"\n\nClaimed **`+{reward_total}` coins**!" if reward_total else ""
        await interaction.response.send_message("**Today's Daily Quests**\n" + "\n".join(lines) + extra, ephemeral=True)

    @app_commands.command(name="profile", description="View your server profile, RPG stats, and unlocked badges.")
    @app_commands.guild_only()
    async def profile_cmd(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        assert interaction.guild is not None
        target = member or interaction.user
        async with self.bot.db.session() as session:
            acc = await get_or_create_economy(session, interaction.guild.id, target.id)
            rpg = await get_or_create_rpg(session, interaction.guild.id, target.id)
            lvl = await session.get(MemberLevel, (interaction.guild.id, target.id))
            badges = list(
                (
                    await session.execute(
                        select(Achievement.badge_key).where(
                            Achievement.guild_id == interaction.guild.id,
                            Achievement.user_id == target.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
        inv = json.loads(rpg.inventory_json or "{}")
        inv_txt = ", ".join(f"{k} x{v}" for k, v in list(inv.items())[:6]) or "Empty"
        badge_txt = ", ".join(badges) or "None yet"
        await interaction.response.send_message(
            f"**{target.display_name}'s Profile**\n"
            f"• Level: `{lvl.level if lvl else 0}` ({lvl.total_xp if lvl else 0:,} XP) · Coins: `{acc.wallet:,}`\n"
            f"• Wordle Wins: `{rpg.wordle_wins}` (Streak `{rpg.wordle_streak}`) · Pet: `{rpg.pet_name or 'None'}`\n"
            f"• Inventory: {inv_txt}\n"
            f"• Badges: {badge_txt}"
        )

    shop_group = app_commands.Group(name="shop", description="Browse, buy, or add roles & items in the server shop.", guild_only=True)

    @shop_group.command(name="list", description="View items & roles available to buy.")
    async def shop_list(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            items = list(
                (await session.execute(select(ShopItem).where(ShopItem.guild_id == interaction.guild.id))).scalars().all()
            )
        if not items:
            await interaction.response.send_message("Shop is empty — admins can add roles with `/shop add-role`.", ephemeral=True)
            return
        lines = [f"`#{i.id}` **{i.name}** — `{i.price:,}` coins ({i.description})" for i in items]
        await interaction.response.send_message("**Server Shop**\n" + "\n".join(lines))

    @shop_group.command(name="add-role", description="List a role in the server shop.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def shop_add_role(self, interaction: discord.Interaction, role: discord.Role, price: int, description: str = "Server role") -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            session.add(ShopItem(guild_id=interaction.guild.id, name=role.name, description=description, price=max(1, price), role_id=role.id))
        await interaction.response.send_message(f"Added `@{role.name}` to `/shop list` for `{price:,}` coins.", ephemeral=True)

    @shop_group.command(name="buy", description="Buy an item or role from the shop by ID.")
    async def shop_buy(self, interaction: discord.Interaction, item_id: int) -> None:
        assert interaction.guild is not None
        assert isinstance(interaction.user, discord.Member)
        async with self.bot.db.session() as session:
            item = await session.get(ShopItem, item_id)
            if item is None or item.guild_id != interaction.guild.id:
                await interaction.response.send_message("Shop item not found.", ephemeral=True)
                return
            acc = await get_or_create_economy(session, interaction.guild.id, interaction.user.id)
            if acc.wallet < item.price:
                await interaction.response.send_message(f"You need `{item.price:,}` coins (have `{acc.wallet:,}`).", ephemeral=True)
                return
            acc.wallet -= item.price
            if item.role_id:
                role = interaction.guild.get_role(item.role_id)
                if role:
                    await interaction.user.add_roles(role, reason="Shop purchase")
        await interaction.response.send_message(f"Bought **{item.name}** for `{item.price:,}` coins!")


async def setup(bot) -> None:
    await bot.add_cog(EconomyRpgCog(bot))
