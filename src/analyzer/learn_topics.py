"""Plain-English educational guides explaining how Discord bots work using live server examples."""

from __future__ import annotations

import discord

LEARN_TOPICS: dict[str, str] = {
    "how-bots-work": "How Discord Bots Work (Gateway vs REST API)",
    "permissions-and-hierarchy": "Permissions & Role Hierarchy",
    "intents": "Gateway Intents & Privileged Toggles",
    "rate-limits": "Discord Rate Limits & Channel Edits",
    "slash-commands": "Slash Commands & Components V2",
}


def render_learn_topic(topic: str, guild: discord.Guild | None, bot_member: discord.Member | None) -> str:
    """Return a clear, jargon-free explanation grounded in this server's real stats."""
    server_line = ""
    if guild is not None and bot_member is not None:
        total_roles = len(guild.roles)
        bot_pos = bot_member.top_role.position
        above_count = sum(1 for r in guild.roles if r.position >= bot_pos and r != bot_member.top_role)
        server_line = (
            f"\n\n**In {guild.name} right now:** my highest role is `@{bot_member.top_role.name}` "
            f"at position `{bot_pos}` out of `{total_roles}` roles (there are `{above_count}` roles at or above me)."
        )

    if topic == "how-bots-work":
        return (
            "**How a Discord Bot Actually Works**\n"
            "A Discord bot talks to Discord over two separate pipes:\n"
            "1. **Gateway (WebSocket — listening):** Discord pushes live events to the bot in real time "
            "(someone sent a message, joined voice, clicked a button, or leveled up).\n"
            "2. **REST API (HTTPS — taking action):** Whenever the bot creates a channel, assigns a role, "
            "or sends a reply, it sends an authenticated request back to Discord.\n"
            "The bot only runs while its Python process is alive — if it stops, slash commands show *'The application did not respond'*."
            f"{server_line}"
        )

    if topic == "permissions-and-hierarchy":
        return (
            "**Permissions & Role Hierarchy (The #1 Reason Bots Fail)**\n"
            "Giving a bot `Administrator` isn't enough by itself. Discord enforces a strict ladder:\n"
            "• Roles are stacked top-to-bottom in **Server Settings → Roles**.\n"
            "• A bot can **only** assign, edit, or delete roles positioned **below** its own highest role.\n"
            "• Channel overwrites can still hide or lock specific channels for individual roles.\n"
            "If a leveling bot isn't handing out `@Level 10`, 90% of the time `@Level 10` is sitting above the bot's role."
            f"{server_line}"
        )

    if topic == "intents":
        return (
            "**Gateway Intents (What Discord Lets a Bot See)**\n"
            "In the **Discord Developer Portal → Bot**, you toggle **Privileged Gateway Intents**:\n"
            "• **Server Members Intent (`GuildMembers`)**: Lets the bot see member joins/leaves and fetch the full member list to sync level roles.\n"
            "• **Message Content Intent (`MessageContent`)**: Lets the bot read normal chat text for XP, custom triggers, auto-slowmode, and `@mention` chats.\n"
            "• Slash commands (`/analyze`, `/features`, `/do`) work even without Message Content!"
            f"{server_line}"
        )

    if topic == "rate-limits":
        return (
            "**Discord Rate Limits (Why Bots Pace Bulk Actions)**\n"
            "Discord limits how fast any bot can call endpoints so servers don't get flooded:\n"
            "• Sending messages: ~5 messages per 5 seconds per channel.\n"
            "• Renaming channels (like live `Members: 120` stats VCs): **strictly 2 edits per 10 minutes per channel**.\n"
            "• That's why our `/do` Operator runs multi-step plans carefully with automatic pacing and previews first."
            f"{server_line}"
        )

    if topic == "slash-commands":
        return (
            "**Slash Commands & Components V2**\n"
            "• **Slash Commands (`/`)** are registered with Discord so users get autocomplete, typed parameters, and permission gating automatically.\n"
            "• **Components V2 (`LayoutView`)** is Discord's newer structured message format — allowing clean containers, sections, dividers, buttons, and dropdowns inside one card instead of messy text walls."
            f"{server_line}"
        )

    return "Pick a topic from the list (`how-bots-work`, `permissions-and-hierarchy`, `intents`, `rate-limits`, `slash-commands`)."
