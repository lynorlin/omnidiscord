# OmniDiscord Bot

An open-source, self-hostable **AI Server Operator, Read-Only Discord Auditor, Automated Workflows Engine, and All-in-One Community Bot** built with **Python 3.12 + `discord.py` 2.7+ (Components V2)**.

## Why OmniDiscord?
- **Read-Only Analyzer First (`/analyze`, `/learn`)**: Explains how Discord bots work using your server's real stats and audits permissions, role hierarchy, `@everyone` leaks, and leveling bugs without changing anything.
- **Permission-Gated AI Operator (`/do`, `/undo`)**: Tell it what to build or fix in plain English—complete with **72 typed Discord tools**, pre-flight permission/hierarchy checks, **Components V2 preview & confirmation buttons**, automatic snapshots, and 1-click undo.
- **Talks Like a Human (`StyleProfiler` + `/persona`)**: Learns your server's real chat cadence and slang, strips robotic AI slop, and respects owner-chosen language modes (`clean`, `casual_slang`, `unfiltered_vibe`) with a strict zero-tolerance safety floor.
- **Zero-Abuse AI Guardrails**: Owner-only default access, off-topic personal-work refusal, sliding per-user cooldowns, daily token & USD circuit breakers, zero shell/file tools, and outbound `SecretScrubber` redaction.
- **27 Toggleable Modules (`/features`) & 14 Automated Workflows (`/workflow`)**: Self-healing leveling + PNG rank cards, economy + daily quests + idle RPG (`/fish`, `/mine`, `/hunt`, `/pet`, `/adventure`), 15+ interactive solo & multiplayer games (`/wordle`, `/2048`, `/minesweeper`, `/trivia`, `/tictactoe`, `/blackjack`, `/slots`, Counting, Word Chain), Voice/TTS & Voice-Note Transcription (`/speak`, `/voice-clip`, No-Mic VC Bridge), Tickets + HTML Transcripts, Moderation/Anti-Raid, Deep Audit Logs + Ghost Ping alerts, Giveaways, Starboard, Birthdays, Invite Tracker, and an optional local FastAPI Dashboard.

## Quick Start (5 Minutes)

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -e ".[dev]"
python -m src.main --setup
python -m src.main --bot
```

See [docs/SELF_HOSTING.md](docs/SELF_HOSTING.md) for the step-by-step Discord Developer Portal guide, [docs/HOW_DISCORD_BOTS_WORK.md](docs/HOW_DISCORD_BOTS_WORK.md) to understand Discord internals, and [docs/FEATURES_AND_COMMANDS.md](docs/FEATURES_AND_COMMANDS.md) for every command.

## License
MIT — free to self-host, fork, and customize.
