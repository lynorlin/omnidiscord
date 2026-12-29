# How Discord Bots Work (Beginner Guide)

1. **Gateway (WebSocket) vs REST API**:
   - The Gateway (`src/bot.py`) receives live events (`on_message`, `on_member_join`, `on_voice_state_update`).
   - The REST API executes actions (`create_text_channel`, `add_roles`, `send`).
2. **Privileged Intents**:
   - `GuildMembers` lets the bot sync level roles and greet joins.
   - `MessageContent` lets the bot read messages for XP, auto-responders, and `@mention` chat.
3. **Role Hierarchy**:
   - Even with `Administrator`, Discord forbids a bot from editing or assigning any role positioned at or above the bot's highest role in **Server Settings → Roles**.
4. **Rate Limits**:
   - Channel renames (like live Stats VCs) are capped by Discord at **2 edits per 10 minutes per channel**, guarded by `src/utils/rate_limiter.py`.
