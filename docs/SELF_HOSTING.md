# Self-Hosting & Discord Developer Portal Setup

1. Open [Discord Developer Portal](https://discord.com/developers/applications) → **New Application** → **Bot**.
2. Click **Reset Token** and copy your Bot Token (never share it!).
3. Scroll to **Privileged Gateway Intents** and turn ON:
   - **Server Members Intent**
   - **Message Content Intent**
4. Run the setup wizard in your terminal:
   ```powershell
   python -m src.main --setup
   ```
5. Open the generated OAuth2 invite URL in your browser and add the bot to your server.
6. In **Server Settings → Roles**, drag the bot's role near the top of the list so it can manage reward roles below it.
7. Start the bot:
   ```powershell
   python -m src.main --bot
   ```
8. Optional local dashboard (`http://127.0.0.1:8080`):
   ```powershell
   python -m src.main --all
   ```
