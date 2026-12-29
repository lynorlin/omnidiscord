"""Module #22: 15+ Solo & Multiplayer Interactive Games, Counting, Word-Chain & Confessions."""

from __future__ import annotations

import json
import random

import discord
from discord import app_commands
from discord.ext import commands

from src.db.models import CountingState
from src.db.repository import get_scoped_games_channel_id, is_module_enabled, set_module_enabled
from src.modules.economy_rpg import advance_quest, get_or_create_economy, get_or_create_rpg
from src.workflows import WorkflowContext

WORDLE_WORDS: tuple[str, ...] = (
    "crane", "slate", "flame", "trace", "spark", "ghost", "brave", "shine", "quest", "cloud",
    "grind", "prism", "storm", "blade", "lucky", "pixel", "charm", "stone", "fresh", "vibes",
)

TRIVIA_BANK: tuple[tuple[str, list[str], int], ...] = (
    ("Which planet has the most moons?", ["Mars", "Saturn", "Venus", "Mercury"], 1),
    ("What HTTP status code means 'Too Many Requests' (rate-limited)?", ["403", "404", "429", "502"], 2),
    ("Which gas makes up ~78% of Earth's atmosphere?", ["Oxygen", "Nitrogen", "Carbon Dioxide", "Argon"], 1),
    ("In Discord, which role ladder rule stops a bot from assigning a role?", ["Role Hierarchy", "Slowmode", "Webhook Limit", "Shard ID"], 0),
)

WYR_PROMPTS: tuple[tuple[str, str], ...] = (
    ("Never lag again in any game", "Always have 10 hours of deep sleep every night"),
    ("Only talk using memes for a week", "Have every message read aloud in VC"),
    ("Win $100k right now", "Get $500 every single week for life"),
)


def score_wordle_guess(guess: str, target: str) -> str:
    """Return Wordle emoji feedback (🟩 exact, 🟨 wrong spot, ⬛ miss)."""
    guess = guess.lower()
    target = target.lower()
    result = ["⬛"] * 5
    remaining = list(target)
    for i in range(5):
        if guess[i] == target[i]:
            result[i] = "🟩"
            remaining[i] = ""
    for i in range(5):
        if result[i] == "⬛" and guess[i] in remaining:
            result[i] = "🟨"
            remaining[remaining.index(guess[i])] = ""
    return "".join(result)


class WordleModal(discord.ui.Modal, title="Guess a 5-Letter Word"):
    word = discord.ui.TextInput(label="Your 5-letter guess", min_length=5, max_length=5)

    def __init__(self, view: WordleView) -> None:
        super().__init__()
        self.game_view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.game_view.submit_guess(interaction, str(self.word))


class WordleView(discord.ui.View):
    def __init__(self, user_id: int, guild_id: int, target: str, session_maker, workflows) -> None:
        super().__init__(timeout=300)
        self.user_id = user_id
        self.guild_id = guild_id
        self.target = target
        self.session_maker = session_maker
        self.workflows = workflows
        self.rows: list[str] = []

    def render(self) -> str:
        board = "\n".join(self.rows) if self.rows else "No guesses yet — click below!"
        return f"**Wordle** ({len(self.rows)}/6)\n{board}"

    async def submit_guess(self, interaction: discord.Interaction, raw_word: str) -> None:
        guess = raw_word.strip().lower()
        if len(guess) != 5 or not guess.isalpha():
            await interaction.response.send_message("Enter a valid 5-letter word.", ephemeral=True)
            return
        fb = score_wordle_guess(guess, self.target)
        self.rows.append(f"`{guess.upper()}` {fb}")
        won = guess == self.target
        lost = not won and len(self.rows) >= 6

        if won or lost:
            for c in self.children:
                if isinstance(c, discord.ui.Button):
                    c.disabled = True
            async with self.session_maker() as session:
                rpg = await get_or_create_rpg(session, self.guild_id, self.user_id)
                if won:
                    rpg.wordle_wins += 1
                    rpg.wordle_streak += 1
                    acc = await get_or_create_economy(session, self.guild_id, self.user_id)
                    acc.wallet += 75
                    await advance_quest(session, self.guild_id, self.user_id, "play_game", 1)
                    if interaction.guild and isinstance(interaction.user, discord.Member):
                        await self.workflows.dispatch(
                            session,
                            WorkflowContext(guild=interaction.guild, trigger_type="game_won", member=interaction.user, channel=interaction.channel),
                        )
                else:
                    rpg.wordle_streak = 0
            status = f"\n\n**Solved in {len(self.rows)}/6!** (`+75` coins)" if won else f"\n\nOut of tries — word was **{self.target.upper()}**."
            await interaction.response.edit_message(content=self.render() + status, view=self)
            return

        await interaction.response.edit_message(content=self.render(), view=self)

    @discord.ui.button(label="Enter Guess", style=discord.ButtonStyle.primary)
    async def guess_btn(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Start your own Wordle with `/wordle`!", ephemeral=True)
            return
        await interaction.response.send_modal(WordleModal(self))


class Game2048View(discord.ui.View):
    def __init__(self, user_id: int) -> None:
        super().__init__(timeout=300)
        self.user_id = user_id
        self.board = [[0] * 4 for _ in range(4)]
        self.score = 0
        self._spawn()
        self._spawn()

    def _spawn(self) -> None:
        empties = [(r, c) for r in range(4) for c in range(4) if self.board[r][c] == 0]
        if empties:
            r, c = random.choice(empties)
            self.board[r][c] = 4 if random.random() < 0.1 else 2

    @staticmethod
    def _slide_row_left(row: list[int]) -> tuple[list[int], int]:
        nums = [x for x in row if x != 0]
        out: list[int] = []
        gained = 0
        i = 0
        while i < len(nums):
            if i + 1 < len(nums) and nums[i] == nums[i + 1]:
                val = nums[i] * 2
                out.append(val)
                gained += val
                i += 2
            else:
                out.append(nums[i])
                i += 1
        out.extend([0] * (4 - len(out)))
        return out, gained

    def move(self, direction: str) -> bool:
        old = [r[:] for r in self.board]
        if direction == "left":
            for r in range(4):
                self.board[r], g = self._slide_row_left(self.board[r])
                self.score += g
        elif direction == "right":
            for r in range(4):
                rev, g = self._slide_row_left(list(reversed(self.board[r])))
                self.board[r] = list(reversed(rev))
                self.score += g
        elif direction == "up":
            for c in range(4):
                col = [self.board[r][c] for r in range(4)]
                slid, g = self._slide_row_left(col)
                self.score += g
                for r in range(4):
                    self.board[r][c] = slid[r]
        elif direction == "down":
            for c in range(4):
                col = [self.board[r][c] for r in range(3, -1, -1)]
                slid, g = self._slide_row_left(col)
                self.score += g
                for r in range(4):
                    self.board[3 - r][c] = slid[r]
        moved = self.board != old
        if moved:
            self._spawn()
        return moved

    def render(self) -> str:
        grid = "\n".join(" ".join(f"{v or '.':>4}" for v in row) for row in self.board)
        return f"**2048** · Score: `{self.score}`\n```\n{grid}\n```"

    async def _act(self, interaction: discord.Interaction, d: str) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Start your own `/2048` game!", ephemeral=True)
            return
        self.move(d)
        await interaction.response.edit_message(content=self.render(), view=self)

    @discord.ui.button(label="⬅️", style=discord.ButtonStyle.secondary)
    async def left(self, i: discord.Interaction, _: discord.ui.Button) -> None:
        await self._act(i, "left")

    @discord.ui.button(label="⬆️", style=discord.ButtonStyle.secondary)
    async def up(self, i: discord.Interaction, _: discord.ui.Button) -> None:
        await self._act(i, "up")

    @discord.ui.button(label="⬇️", style=discord.ButtonStyle.secondary)
    async def down(self, i: discord.Interaction, _: discord.ui.Button) -> None:
        await self._act(i, "down")

    @discord.ui.button(label="➡️", style=discord.ButtonStyle.secondary)
    async def right(self, i: discord.Interaction, _: discord.ui.Button) -> None:
        await self._act(i, "right")


class TriviaPromptView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=120)
        q, opts, ans = random.choice(TRIVIA_BANK)
        self.question = q
        self.answer_idx = ans
        self.answered = False
        for idx, opt in enumerate(opts):
            btn = discord.ui.Button(label=opt[:80], style=discord.ButtonStyle.primary)
            btn.callback = self._make_cb(idx, opt)  # type: ignore[method-assign]
            self.add_item(btn)

    def _make_cb(self, idx: int, opt: str):
        async def _cb(interaction: discord.Interaction) -> None:
            if self.answered:
                await interaction.response.send_message("Already answered!", ephemeral=True)
                return
            self.answered = True
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            if idx == self.answer_idx:
                await interaction.response.edit_message(
                    content=f"**Trivia:** {self.question}\n{interaction.user.mention} nailed it (**{opt}**)!",
                    view=self,
                )
            else:
                await interaction.response.edit_message(
                    content=f"**Trivia:** {self.question}\n{interaction.user.mention} missed (`{opt}`).",
                    view=self,
                )
        return _cb


class TicTacToeView(discord.ui.View):
    def __init__(self, p1_id: int, p2_id: int | None) -> None:
        super().__init__(timeout=180)
        self.p1_id = p1_id
        self.p2_id = p2_id  # None means vs Bot AI
        self.turn = p1_id
        self.board = [" "] * 9
        for idx in range(9):
            btn = discord.ui.Button(label="\u200b", style=discord.ButtonStyle.secondary, row=idx // 3)
            btn.callback = self._make_cb(idx, btn)  # type: ignore[method-assign]
            self.add_item(btn)

    def _winner(self) -> str | None:
        lines = ((0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6))
        for a, b, c in lines:
            if self.board[a] != " " and self.board[a] == self.board[b] == self.board[c]:
                return self.board[a]
        if " " not in self.board:
            return "DRAW"
        return None

    def _make_cb(self, idx: int, btn: discord.ui.Button):
        async def _cb(interaction: discord.Interaction) -> None:
            if self.p2_id is not None and interaction.user.id != self.turn:
                await interaction.response.send_message("Wait your turn!", ephemeral=True)
                return
            if self.p2_id is None and interaction.user.id != self.p1_id:
                await interaction.response.send_message("Start your own `/tictactoe`!", ephemeral=True)
                return
            mark = "X" if self.turn == self.p1_id else "O"
            self.board[idx] = mark
            btn.label = mark
            btn.style = discord.ButtonStyle.danger if mark == "X" else discord.ButtonStyle.primary
            btn.disabled = True

            res = self._winner()
            if res is None and self.p2_id is None:
                empties = [i for i, v in enumerate(self.board) if v == " "]
                if empties:
                    bot_idx = random.choice(empties)
                    self.board[bot_idx] = "O"
                    bot_btn = self.children[bot_idx]
                    if isinstance(bot_btn, discord.ui.Button):
                        bot_btn.label = "O"
                        bot_btn.style = discord.ButtonStyle.primary
                        bot_btn.disabled = True
                res = self._winner()
            elif res is None and self.p2_id is not None:
                self.turn = self.p2_id if self.turn == self.p1_id else self.p1_id

            if res:
                for c in self.children:
                    if isinstance(c, discord.ui.Button):
                        c.disabled = True
                txt = "Draw game!" if res == "DRAW" else f"**{res} wins!**"
                await interaction.response.edit_message(content=f"**Tic-Tac-Toe** — {txt}", view=self)
                return
            await interaction.response.edit_message(content="**Tic-Tac-Toe** — Make your move!", view=self)
        return _cb


class Connect4View(discord.ui.View):
    def __init__(self, p1_id: int, p2_id: int | None) -> None:
        super().__init__(timeout=300)
        self.p1_id = p1_id
        self.p2_id = p2_id
        self.turn = p1_id
        self.grid = [["⚫"] * 7 for _ in range(6)]
        for col in range(7):
            btn = discord.ui.Button(label=str(col + 1), style=discord.ButtonStyle.secondary, row=col // 4)
            btn.callback = self._make_col_cb(col)  # type: ignore[method-assign]
            self.add_item(btn)

    def render(self, status: str = "") -> str:
        rows = "\n".join("".join(r) for r in self.grid)
        cols = "1️⃣2️⃣3️⃣4️⃣5️⃣6️⃣7️⃣"
        return f"**Connect 4**\n{rows}\n{cols}" + (f"\n{status}" if status else "")

    def _drop(self, col: int, disc: str) -> bool:
        for r in range(5, -1, -1):
            if self.grid[r][col] == "⚫":
                self.grid[r][col] = disc
                return True
        return False

    def _has_win(self, d: str) -> bool:
        for r in range(6):
            for c in range(7):
                if c + 3 < 7 and all(self.grid[r][c + i] == d for i in range(4)):
                    return True
                if r + 3 < 6 and all(self.grid[r + i][c] == d for i in range(4)):
                    return True
                if r + 3 < 6 and c + 3 < 7 and all(self.grid[r + i][c + i] == d for i in range(4)):
                    return True
                if r + 3 < 6 and c - 3 >= 0 and all(self.grid[r + i][c - i] == d for i in range(4)):
                    return True
        return False

    def _make_col_cb(self, col: int):
        async def _cb(interaction: discord.Interaction) -> None:
            if self.p2_id is not None and interaction.user.id != self.turn:
                await interaction.response.send_message("Wait your turn!", ephemeral=True)
                return
            if self.p2_id is None and interaction.user.id != self.p1_id:
                await interaction.response.send_message("Start your own `/connect4`!", ephemeral=True)
                return
            disc = "🔴" if self.turn == self.p1_id else "🟡"
            if not self._drop(col, disc):
                await interaction.response.send_message("That column is full!", ephemeral=True)
                return
            if self._has_win(disc):
                for c in self.children:
                    if isinstance(c, discord.ui.Button):
                        c.disabled = True
                await interaction.response.edit_message(content=self.render(f"{disc} wins!"), view=self)
                return
            if self.p2_id is None:
                valid_cols = [c for c in range(7) if self.grid[0][c] == "⚫"]
                if valid_cols:
                    self._drop(random.choice(valid_cols), "🟡")
                    if self._has_win("🟡"):
                        for c in self.children:
                            if isinstance(c, discord.ui.Button):
                                c.disabled = True
                        await interaction.response.edit_message(content=self.render("🟡 Omni Bot wins!"), view=self)
                        return
            else:
                self.turn = self.p2_id if self.turn == self.p1_id else self.p1_id
            await interaction.response.edit_message(content=self.render(), view=self)
        return _cb


class HangmanModal(discord.ui.Modal, title="Guess a Letter"):
    letter = discord.ui.TextInput(label="Single letter (A-Z)", min_length=1, max_length=1)

    def __init__(self, view: HangmanView) -> None:
        super().__init__()
        self.game_view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.game_view.guess_letter(interaction, str(self.letter))


class HangmanView(discord.ui.View):
    def __init__(self, word: str) -> None:
        super().__init__(timeout=300)
        self.word = word.lower()
        self.guessed: set[str] = set()
        self.wrong: list[str] = []

    def render(self) -> str:
        masked = " ".join(c.upper() if c in self.guessed else "_" for c in self.word)
        misses = ", ".join(self.wrong) or "None"
        return f"**Hangman** ({len(self.wrong)}/6 mistakes)\n`{masked}`\nMisses: `{misses}`"

    async def guess_letter(self, interaction: discord.Interaction, raw: str) -> None:
        ch = raw.strip().lower()
        if len(ch) != 1 or not ch.isalpha():
            await interaction.response.send_message("Pick 1 letter A-Z.", ephemeral=True)
            return
        if ch in self.guessed or ch in self.wrong:
            await interaction.response.send_message(f"Already tried `{ch.upper()}`.", ephemeral=True)
            return
        if ch in self.word:
            self.guessed.add(ch)
        else:
            self.wrong.append(ch.upper())

        won = all(c in self.guessed for c in self.word)
        lost = len(self.wrong) >= 6
        if won or lost:
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            tail = "\n\n**You saved it!**" if won else f"\n\nGame over — word was **{self.word.upper()}**."
            await interaction.response.edit_message(content=self.render() + tail, view=self)
            return
        await interaction.response.edit_message(content=self.render(), view=self)

    @discord.ui.button(label="Guess Letter", style=discord.ButtonStyle.primary)
    async def guess_btn(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(HangmanModal(self))


class MemoryView(discord.ui.View):
    def __init__(self, user_id: int) -> None:
        super().__init__(timeout=180)
        self.user_id = user_id
        self.emojis = ["🟥", "🟦", "🟩", "🟨"]
        self.sequence = [random.choice(self.emojis) for _ in range(4)]
        self.inputs: list[str] = []
        self.revealed = True

        self.start_btn = discord.ui.Button(label="Hide & Recall", style=discord.ButtonStyle.primary)
        self.start_btn.callback = self._hide_cb  # type: ignore[method-assign]
        self.add_item(self.start_btn)

        for em in self.emojis:
            btn = discord.ui.Button(label=em, style=discord.ButtonStyle.secondary, disabled=True)
            btn.callback = self._make_pick_cb(em)  # type: ignore[method-assign]
            self.add_item(btn)

    async def _hide_cb(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Start your own `/memory` game!", ephemeral=True)
            return
        self.revealed = False
        self.start_btn.disabled = True
        for item in self.children:
            if isinstance(item, discord.ui.Button) and item is not self.start_btn:
                item.disabled = False
        await interaction.response.edit_message(content="**Memory Pattern:** Now tap the 4 colors in exact order!", view=self)

    def _make_pick_cb(self, em: str):
        async def _cb(interaction: discord.Interaction) -> None:
            if interaction.user.id != self.user_id:
                return
            self.inputs.append(em)
            if len(self.inputs) < len(self.sequence):
                await interaction.response.edit_message(
                    content=f"**Memory Pattern:** Entered `{' '.join(self.inputs)}` ({len(self.inputs)}/4)",
                    view=self,
                )
                return
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            ok = self.inputs == self.sequence
            msg = f"**{'Perfect recall!' if ok else 'Missed!'}** Target was `{' '.join(self.sequence)}`"
            await interaction.response.edit_message(content=msg, view=self)
        return _cb


class GamesCog(commands.Cog):
    """15+ Solo & Multiplayer Interactive Games, Counting, Word-Chain, and Confessions."""

    def __init__(self, bot) -> None:
        self.bot = bot

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is None or interaction.command is None:
            return True
        if interaction.command.name == "games-channel":
            return True
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, interaction.guild.id, "games"):
                await interaction.response.send_message("Games module is turned off in `/features`.", ephemeral=True)
                return False
            ch_id = await get_scoped_games_channel_id(session, interaction.guild.id)
            if ch_id and interaction.channel_id != ch_id:
                await interaction.response.send_message(
                    f"Head over to <#{ch_id}> for mini-games so main chat stays clean!",
                    ephemeral=True,
                )
                return False
        return True

    @app_commands.command(name="games-channel", description="Lock mini-games to one channel (or leave empty to allow anywhere).")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def games_channel_cmd(
        self, interaction: discord.Interaction, channel: discord.TextChannel | None = None
    ) -> None:
        assert interaction.guild is not None
        async with self.bot.db.session() as session:
            await set_module_enabled(
                session,
                interaction.guild.id,
                "games",
                True,
                {"games_channel_id": channel.id if channel else None},
            )
        if channel:
            await interaction.response.send_message(f"Mini-games are now scoped to <#{channel.id}>.", ephemeral=True)
        else:
            await interaction.response.send_message("Mini-games are now allowed in any channel.", ephemeral=True)

    @app_commands.command(name="wordle", description="Play solo 5-letter Wordle with streaks and coin rewards.")
    @app_commands.guild_only()
    async def wordle_cmd(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        view = WordleView(
            interaction.user.id,
            interaction.guild.id,
            random.choice(WORDLE_WORDS),
            self.bot.db.session,
            self.bot.workflows,
        )
        await interaction.response.send_message(view.render(), view=view)

    @app_commands.command(name="2048", description="Play interactive 2048 right inside Discord.")
    async def game_2048_cmd(self, interaction: discord.Interaction) -> None:
        view = Game2048View(interaction.user.id)
        await interaction.response.send_message(view.render(), view=view)

    @app_commands.command(name="minesweeper", description="Generate a solo Minesweeper spoiler-grid puzzle.")
    async def minesweeper_cmd(self, interaction: discord.Interaction, size: app_commands.Range[int, 5, 8] = 6, mines: int = 6) -> None:
        grid = [[0] * size for _ in range(size)]
        coords = [(r, c) for r in range(size) for c in range(size)]
        for r, c in random.sample(coords, k=min(mines, size * size - 1)):
            grid[r][c] = -1
        for r in range(size):
            for c in range(size):
                if grid[r][c] == -1:
                    continue
                grid[r][c] = sum(
                    1
                    for dr in (-1, 0, 1)
                    for dc in (-1, 0, 1)
                    if 0 <= r + dr < size and 0 <= c + dc < size and grid[r + dr][c + dc] == -1
                )
        icons = {-1: "💣", 0: "0️⃣", 1: "1️⃣", 2: "2️⃣", 3: "3️⃣", 4: "4️⃣", 5: "5️⃣", 6: "6️⃣", 7: "7️⃣", 8: "8️⃣"}
        out = "\n".join("".join(f"||{icons[grid[r][c]]}||" for c in range(size)) for r in range(size))
        await interaction.response.send_message(f"**Minesweeper ({size}x{size}, {mines} mines)**\n{out}")

    @app_commands.command(name="trivia", description="Drop an instant button Trivia question.")
    async def trivia_cmd(self, interaction: discord.Interaction) -> None:
        view = TriviaPromptView()
        await interaction.response.send_message(f"**Trivia:** {view.question}", view=view)

    @app_commands.command(name="tictactoe", description="Play Tic-Tac-Toe vs the bot or another member.")
    async def tictactoe_cmd(self, interaction: discord.Interaction, opponent: discord.Member | None = None) -> None:
        valid_opp = opponent if (opponent is not None and not opponent.bot and opponent.id != interaction.user.id) else None
        p2 = valid_opp.id if valid_opp is not None else None
        view = TicTacToeView(interaction.user.id, p2)
        vs = valid_opp.mention if valid_opp is not None else "Omni Bot"
        await interaction.response.send_message(f"**Tic-Tac-Toe:** {interaction.user.mention} vs {vs}", view=view)

    @app_commands.command(name="connect4", description="Play Connect 4 vs the bot or another member.")
    async def connect4_cmd(self, interaction: discord.Interaction, opponent: discord.Member | None = None) -> None:
        valid_opp = opponent if (opponent is not None and not opponent.bot and opponent.id != interaction.user.id) else None
        p2 = valid_opp.id if valid_opp is not None else None
        view = Connect4View(interaction.user.id, p2)
        vs = valid_opp.mention if valid_opp is not None else "Omni Bot"
        await interaction.response.send_message(view.render(f"{interaction.user.mention} vs {vs}"), view=view)

    @app_commands.command(name="hangman", description="Play Hangman with a live word-reveal board.")
    async def hangman_cmd(self, interaction: discord.Interaction) -> None:
        view = HangmanView(random.choice(WORDLE_WORDS))
        await interaction.response.send_message(view.render(), view=view)

    @app_commands.command(name="memory", description="Play a solo color-pattern recall game.")
    async def memory_cmd(self, interaction: discord.Interaction) -> None:
        view = MemoryView(interaction.user.id)
        await interaction.response.send_message(
            f"**Memory Pattern:** Memorize `{' '.join(view.sequence)}` then click **Hide & Recall**!",
            view=view,
        )

    @app_commands.command(name="rps", description="Play Rock Paper Scissors.")
    @app_commands.choices(
        pick=[
            app_commands.Choice(name="Rock", value="rock"),
            app_commands.Choice(name="Paper", value="paper"),
            app_commands.Choice(name="Scissors", value="scissors"),
        ]
    )
    async def rps_cmd(self, interaction: discord.Interaction, pick: str) -> None:
        bot_pick = random.choice(("rock", "paper", "scissors"))
        wins = {("rock", "scissors"), ("paper", "rock"), ("scissors", "paper")}
        if pick == bot_pick:
            outcome = "Tie!"
        elif (pick, bot_pick) in wins:
            outcome = "You win!"
        else:
            outcome = "I win!"
        await interaction.response.send_message(f"You picked **{pick}**, I picked **{bot_pick}** — {outcome}")

    @app_commands.command(name="blackjack", description="Play a quick hand of Blackjack (bet optional coins).")
    @app_commands.guild_only()
    async def blackjack_cmd(self, interaction: discord.Interaction, bet: int = 25) -> None:
        assert interaction.guild is not None
        bet = max(0, bet)
        player = random.randint(14, 21)
        dealer = random.randint(15, 22)
        won = player <= 21 and (dealer > 21 or player > dealer)
        async with self.bot.db.session() as session:
            acc = await get_or_create_economy(session, interaction.guild.id, interaction.user.id)
            if bet > 0 and acc.wallet < bet:
                await interaction.response.send_message("Not enough coins for that bet.", ephemeral=True)
                return
            if won:
                acc.wallet += bet
            elif player != dealer:
                acc.wallet -= bet
        res = "You win!" if won else ("Push (tie)!" if player == dealer else "Dealer wins.")
        await interaction.response.send_message(f"**Blackjack** — You: `{player}` vs Dealer: `{dealer}` · {res}")

    @app_commands.command(name="slots", description="Spin the solo server slots.")
    @app_commands.guild_only()
    async def slots_cmd(self, interaction: discord.Interaction, bet: int = 20) -> None:
        assert interaction.guild is not None
        syms = ["🍒", "🍋", "💎", "7️⃣", "🔔"]
        roll = [random.choice(syms) for _ in range(3)]
        mult = 5 if len(set(roll)) == 1 else (2 if len(set(roll)) == 2 else 0)
        net = bet * mult - bet
        async with self.bot.db.session() as session:
            acc = await get_or_create_economy(session, interaction.guild.id, interaction.user.id)
            if acc.wallet < bet:
                await interaction.response.send_message("Not enough coins.", ephemeral=True)
                return
            acc.wallet += net
        await interaction.response.send_message(f"[ {' | '.join(roll)} ] — Net `{net:+}` coins!")

    @app_commands.command(name="wouldyourather", description="Drop a Would-You-Rather native poll to spark chat.")
    async def wyr_cmd(self, interaction: discord.Interaction) -> None:
        a, b = random.choice(WYR_PROMPTS)
        from datetime import timedelta

        poll = discord.Poll(question="Would You Rather...", duration=timedelta(hours=12))
        poll.add_answer(text=a[:55])
        poll.add_answer(text=b[:55])
        await interaction.response.send_message(poll=poll)

    @app_commands.command(name="higherlower", description="Guess if the next hidden number (1-100) is higher or lower.")
    async def higherlower_cmd(self, interaction: discord.Interaction, guess: str) -> None:
        cur = random.randint(15, 85)
        nxt = random.randint(1, 100)
        g = guess.lower()
        win = (g.startswith("h") and nxt > cur) or (g.startswith("l") and nxt < cur)
        await interaction.response.send_message(
            f"Current: `{cur}` · Next was: `{nxt}` — **{'Correct!' if win else 'Missed!'}**"
        )

    @app_commands.command(name="unscramble", description="Get a scrambled word challenge to solve in chat.")
    async def unscramble_cmd(self, interaction: discord.Interaction) -> None:
        word = random.choice(WORDLE_WORDS)
        letters = list(word)
        random.shuffle(letters)
        await interaction.response.send_message(
            f"**Unscramble this word:** `{''.join(letters).upper()}` ||Answer: {word.upper()}||"
        )

    @app_commands.command(name="confess", description="Post an anonymous confession cleanly (zero username shown).")
    @app_commands.guild_only()
    async def confess_cmd(self, interaction: discord.Interaction, text: str) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        await interaction.response.send_message("Posted anonymously!", ephemeral=True)
        await interaction.channel.send(f"**Anonymous Confession:**\n> {text[:1500]}")

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return
        async with self.bot.db.session() as session:
            if not await is_module_enabled(session, message.guild.id, "games"):
                return
            state = await session.get(CountingState, message.channel.id)
            if state is None:
                return
            txt = message.content.strip()
            if state.mode == "counting":
                if not txt.isdigit():
                    return
                num = int(txt)
                if message.author.id == state.last_user_id or num != state.current_number + 1:
                    saves = json.loads(state.save_tokens_json or "{}")
                    user_saves = int(saves.get(str(message.author.id), 0))
                    if user_saves > 0:
                        saves[str(message.author.id)] = user_saves - 1
                        state.save_tokens_json = json.dumps(saves)
                        await message.reply(f"Used a Save Token! Streak kept alive at `{state.current_number}`.")
                        return
                    old_streak = state.current_number
                    state.current_number = 0
                    state.last_user_id = None
                    await message.add_reaction("❌")
                    await message.channel.send(f"Ruined at `{old_streak}`! Back to `1`.")
                    return
                state.current_number = num
                state.high_score = max(state.high_score, num)
                state.last_user_id = message.author.id
                await message.add_reaction("✅")
            elif state.mode == "word_chain":
                word = txt.split()[0].lower() if txt else ""
                if not word.isalpha():
                    return
                if state.last_word and (not word.startswith(state.last_word[-1]) or message.author.id == state.last_user_id):
                    await message.add_reaction("❌")
                    return
                state.last_word = word
                state.last_user_id = message.author.id
                await message.add_reaction("✅")


async def setup(bot) -> None:
    await bot.add_cog(GamesCog(bot))
