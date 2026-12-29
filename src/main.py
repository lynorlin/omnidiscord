"""CLI entrypoint: supports --setup wizard, --bot, --dashboard, or --all."""

from __future__ import annotations

import argparse
import asyncio
import secrets
from pathlib import Path

import uvicorn

from src.bot import OmniDiscordBot
from src.config import Settings, get_settings
from src.dashboard import create_dashboard_app
from src.db import DatabaseManager


def compute_least_privilege_permissions() -> int:
    """Exact granular Discord permissions needed without dangerous Administrator."""
    import discord

    perms = discord.Permissions(
        view_channel=True,
        manage_channels=True,
        manage_roles=True,
        manage_webhooks=True,
        manage_events=True,
        manage_threads=True,
        create_public_threads=True,
        create_private_threads=True,
        send_messages=True,
        send_messages_in_threads=True,
        send_polls=True,
        embed_links=True,
        attach_files=True,
        read_message_history=True,
        add_reactions=True,
        use_external_emojis=True,
        manage_messages=True,
        moderate_members=True,
        kick_members=True,
        ban_members=True,
        change_nickname=True,
        manage_nicknames=True,
        connect=True,
        speak=True,
        move_members=True,
        view_audit_log=True,
    )
    return perms.value


def generate_invite_url(client_id: str, least_privilege: bool = True) -> str:
    perm_val = compute_least_privilege_permissions() if least_privilege else 8
    return (
        f"https://discord.com/oauth2/authorize?client_id={client_id}"
        f"&permissions={perm_val}&integration_type=0&scope=bot%20applications.commands"
    )


def run_setup_wizard() -> None:
    print("\n=== OmniDiscord Bot Interactive Setup Wizard ===\n")
    print("Need a bot token? Go to https://discord.com/developers/applications -> New Application -> Bot.")
    print("Enable BOTH 'Server Members Intent' and 'Message Content Intent' under Bot -> Privileged Gateway Intents.\n")

    from dotenv import dotenv_values

    existing = dotenv_values(".env") if Path(".env").exists() else {}

    token = input("1. Paste your DISCORD_TOKEN (Enter to keep existing): ").strip() or (existing.get("DISCORD_TOKEN") or "")
    client_id = input("2. Paste your DISCORD_CLIENT_ID (Enter to keep existing): ").strip() or (existing.get("DISCORD_CLIENT_ID") or "")
    owner_id = input("3. Paste your Discord User ID (Enter to keep existing): ").strip() or (existing.get("BOT_OWNER_IDS") or "")
    provider = (
        input(
            "4. AI Provider (auto_free / groq / gemini / sambanova / nvidia / openrouter / ollama / openai / anthropic / none) [auto_free]: "
        )
        .strip()
        .lower()
        or (existing.get("AI_PROVIDER") or "auto_free")
    )

    gemini_key = existing.get("GEMINI_API_KEY") or ""
    groq_key = existing.get("GROQ_API_KEY") or ""
    sambanova_key = existing.get("SAMBANOVA_API_KEY") or ""
    nvidia_key = existing.get("NVIDIA_API_KEY") or ""
    openrouter_key = existing.get("OPENROUTER_API_KEY") or ""
    openai_key = existing.get("OPENAI_API_KEY") or ""
    anthropic_key = existing.get("ANTHROPIC_API_KEY") or ""
    default_model = existing.get("AI_MODEL") or ""
    if provider == "auto_free":
        print("   Paste any FREE API keys (comma-separated supported; press Enter to keep existing):")
        groq_key = input("   - GROQ_API_KEY (console.groq.com): ").strip() or groq_key
        gemini_key = input("   - GEMINI_API_KEY (aistudio.google.com): ").strip() or gemini_key
        sambanova_key = input("   - SAMBANOVA_API_KEY (cloud.sambanova.ai): ").strip() or sambanova_key
        nvidia_key = input("   - NVIDIA_API_KEY (build.nvidia.com): ").strip() or nvidia_key
        openrouter_key = input("   - OPENROUTER_API_KEY (openrouter.ai): ").strip() or openrouter_key
    elif provider == "groq":
        groq_key = input("   Paste GROQ_API_KEY: ").strip() or groq_key
        default_model = "qwen/qwen3.8-27b"
    elif provider == "gemini":
        gemini_key = input("   Paste GEMINI_API_KEY: ").strip() or gemini_key
        default_model = "gemini-2.5-flash"
    elif provider == "sambanova":
        sambanova_key = input("   Paste SAMBANOVA_API_KEY: ").strip() or sambanova_key
        default_model = "gpt-oss-120b"
    elif provider == "nvidia":
        nvidia_key = input("   Paste NVIDIA_API_KEY: ").strip()
        default_model = "meta/llama-3.3-70b-instruct"
    elif provider == "openrouter":
        openrouter_key = input("   Paste OPENROUTER_API_KEY: ").strip()
        default_model = "meta-llama/llama-3.3-70b-instruct:free"
    elif provider == "ollama":
        default_model = "llama3.2"
    elif provider == "openai":
        openai_key = input("   Paste OPENAI_API_KEY: ").strip()
        default_model = "gpt-4o-mini"
    elif provider == "anthropic":
        anthropic_key = input("   Paste ANTHROPIC_API_KEY: ").strip()
        default_model = "claude-3-5-haiku-latest"

    ai_mode = input("5. Who can talk to AI? (owner_only / trusted_roles / channel_scoped) [owner_only]: ").strip() or "owner_only"
    dash_token = secrets.token_urlsafe(24)

    env_text = (
        f"DISCORD_TOKEN={token}\n"
        f"DISCORD_CLIENT_ID={client_id}\n"
        f"BOT_OWNER_IDS={owner_id}\n"
        "DEFAULT_PREFIX=!\n"
        "DATABASE_URL=sqlite+aiosqlite:///data/bot.db\n"
        f"AI_PROVIDER={provider}\n"
        f"AI_MODEL={default_model}\n"
        f"GEMINI_API_KEY={gemini_key}\n"
        f"GROQ_API_KEY={groq_key}\n"
        f"SAMBANOVA_API_KEY={sambanova_key}\n"
        f"NVIDIA_API_KEY={nvidia_key}\n"
        f"OPENROUTER_API_KEY={openrouter_key}\n"
        f"OPENAI_API_KEY={openai_key}\n"
        f"ANTHROPIC_API_KEY={anthropic_key}\n"
        "OLLAMA_BASE_URL=http://127.0.0.1:11434/v1\n"
        "OLLAMA_MODEL=llama3.2\n"
        f"AI_ACCESS_MODE={ai_mode}\n"
        "AI_ALLOWED_CHANNEL_IDS=\n"
        "AI_ALLOW_DMS=false\n"
        "AI_DAILY_TOKEN_CAP=250000\n"
        "AI_DAILY_BUDGET_USD=2.50\n"
        "AI_PUBLIC_RATE_LIMIT_PER_MIN=5\n"
        "AI_PUBLIC_DAILY_LIMIT_PER_USER=20\n"
        "AI_MAX_PUBLIC_INPUT_CHARS=500\n"
        "AI_MAX_PUBLIC_OUTPUT_TOKENS=250\n"
        "DEFAULT_PERSONA_PRESET=natural\n"
        "DEFAULT_PROFANITY_MODE=clean\n"
        "TTS_DEFAULT_VOICE=en-US-AndrewNeural\n"
        "WHISPER_MODE=off\n"
        "DASHBOARD_ENABLED=false\n"
        "DASHBOARD_HOST=127.0.0.1\n"
        "DASHBOARD_PORT=8080\n"
        f"DASHBOARD_ADMIN_TOKEN={dash_token}\n"
    )
    Path(".env").write_text(env_text, encoding="utf-8")
    print("\nSaved .env cleanly!")
    if client_id:
        print(f"Recommended Safe Invite (No Admin perm):\n{generate_invite_url(client_id, least_privilege=True)}\n")
        print(f"Optional Full-Admin Invite:\n{generate_invite_url(client_id, least_privilege=False)}\n")
    print("Run the bot anytime with: python -m src.main --bot\n")


async def _run_async(run_bot: bool, run_dash: bool, settings: Settings) -> None:
    tasks_to_run = []
    bot: OmniDiscordBot | None = None
    db_for_dash: DatabaseManager | None = None

    if run_bot:
        token = settings.discord_token.get_secret_value().strip()
        if not token or token == "your_discord_bot_token_here":
            raise SystemExit("Missing DISCORD_TOKEN in .env. Run `python -m src.main --setup` first.")
        bot = OmniDiscordBot(settings)
        tasks_to_run.append(bot.start(token))

    if run_dash:
        if bot is not None:
            dash_db = bot.db
        else:
            dash_db = DatabaseManager(settings.database_url)
            await dash_db.init_models()
            db_for_dash = dash_db
        app = create_dashboard_app(settings, dash_db)
        config = uvicorn.Config(app, host=settings.dashboard_host, port=settings.dashboard_port, log_level="info")
        server = uvicorn.Server(config)
        tasks_to_run.append(server.serve())

    try:
        await asyncio.gather(*tasks_to_run)
    finally:
        if bot is not None:
            await bot.close()
        if db_for_dash is not None:
            await db_for_dash.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="OmniDiscord Open-Source Bot & Dashboard")
    parser.add_argument("--setup", action="store_true", help="Run interactive .env & Discord invite setup wizard")
    parser.add_argument("--bot", action="store_true", help="Start the Discord bot")
    parser.add_argument("--dashboard", action="store_true", help="Start the local FastAPI web dashboard")
    parser.add_argument("--all", action="store_true", help="Start both the Discord bot and local dashboard")
    args = parser.parse_args()

    if args.setup:
        run_setup_wizard()
        return

    settings = get_settings()
    run_bot = args.bot or args.all or (not args.dashboard)
    run_dash = args.dashboard or args.all or settings.dashboard_enabled
    asyncio.run(_run_async(run_bot=run_bot, run_dash=run_dash, settings=settings))


if __name__ == "__main__":
    main()
