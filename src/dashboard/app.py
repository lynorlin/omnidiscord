"""Local-first FastAPI admin dashboard bound to 127.0.0.1 by default."""

from __future__ import annotations

import hmac
import html

from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import select

from src.config import Settings
from src.db.models import OperatorAuditLog, ServerWorkflow
from src.db.repository import (
    FEATURE_PRESETS,
    apply_feature_preset,
    get_daily_ai_totals,
    get_module_states,
    set_module_enabled,
)
from src.db.session import DatabaseManager


class ToggleRequest(BaseModel):
    module_name: str
    enabled: bool


class PresetRequest(BaseModel):
    preset_name: str


def create_dashboard_app(settings: Settings, db: DatabaseManager) -> FastAPI:
    app = FastAPI(title="OmniDiscord Local Dashboard", docs_url=None, redoc_url=None)

    def verify_admin(x_admin_token: str = Header(default="")) -> None:
        expected = settings.dashboard_admin_token.get_secret_value()
        if not expected or expected == "change-me-to-a-long-random-secret":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Set a strong DASHBOARD_ADMIN_TOKEN in .env before using dashboard APIs.",
            )
        if not hmac.compare_digest(x_admin_token, expected):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid admin token.")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        presets_html = "".join(f"<li><code>{html.escape(p)}</code></li>" for p in FEATURE_PRESETS)
        return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>OmniDiscord Dashboard</title>
<style>body{{font-family:system-ui,sans-serif;max-width:860px;margin:40px auto;padding:0 16px;background:#111318;color:#eef1f6;}}
.card{{background:#1b1f27;border:1px solid #2b313d;border-radius:12px;padding:18px;margin-bottom:16px;}}
code{{background:#262c38;padding:2px 6px;border-radius:5px;}}</style></head>
<body>
<h1>OmniDiscord Local Admin Dashboard</h1>
<div class="card">
  <p>Bound safely to <code>{html.escape(settings.dashboard_host)}:{settings.dashboard_port}</code>.</p>
  <p>AI Provider: <code>{html.escape(settings.ai_provider)}</code> · Access Mode: <code>{html.escape(settings.ai_access_mode)}</code></p>
</div>
<div class="card">
  <h3>JSON API Endpoints (Send <code>X-Admin-Token</code> header)</h3>
  <ul>
    <li><code>GET /api/health</code> — Runtime &amp; 24h AI spend summary</li>
    <li><code>GET /api/guilds/{{guild_id}}/modules</code> — View all 27 module states</li>
    <li><code>POST /api/guilds/{{guild_id}}/modules/toggle</code> — Toggle a module</li>
    <li><code>POST /api/guilds/{{guild_id}}/presets</code> — Apply a preset</li>
    <li><code>GET /api/guilds/{{guild_id}}/workflows</code> — List server workflows</li>
    <li><code>GET /api/guilds/{{guild_id}}/audit-logs</code> — Recent operator audit logs</li>
  </ul>
  <p>Available Presets:</p><ul>{presets_html}</ul>
</div>
</body></html>"""

    @app.get("/api/health")
    async def health() -> dict[str, object]:
        async with db.session() as session:
            tokens, usd = await get_daily_ai_totals(session)
        return {
            "status": "ok",
            "ai_provider": settings.ai_provider,
            "ai_access_mode": settings.ai_access_mode,
            "daily_tokens_used": tokens,
            "daily_budget_usd_used": round(usd, 4),
        }

    @app.get("/api/guilds/{guild_id}/modules", dependencies=[Depends(verify_admin)])
    async def list_modules(guild_id: int) -> dict[str, bool]:
        async with db.session() as session:
            return await get_module_states(session, guild_id)

    @app.post("/api/guilds/{guild_id}/modules/toggle", dependencies=[Depends(verify_admin)])
    async def toggle_module(guild_id: int, body: ToggleRequest) -> dict[str, object]:
        async with db.session() as session:
            try:
                await set_module_enabled(session, guild_id, body.module_name, body.enabled)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"ok": True, "modules": await get_module_states(session, guild_id)}

    @app.post("/api/guilds/{guild_id}/presets", dependencies=[Depends(verify_admin)])
    async def apply_preset(guild_id: int, body: PresetRequest) -> dict[str, object]:
        async with db.session() as session:
            try:
                state = await apply_feature_preset(session, guild_id, body.preset_name)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"ok": True, "modules": state}

    @app.get("/api/guilds/{guild_id}/workflows", dependencies=[Depends(verify_admin)])
    async def list_workflows(guild_id: int) -> list[dict[str, object]]:
        async with db.session() as session:
            rows = (await session.execute(select(ServerWorkflow).where(ServerWorkflow.guild_id == guild_id))).scalars().all()
            return [
                {"id": w.id, "name": w.name, "trigger": w.trigger_type, "enabled": w.enabled}
                for w in rows
            ]

    @app.get("/api/guilds/{guild_id}/audit-logs", dependencies=[Depends(verify_admin)])
    async def list_audit_logs(guild_id: int) -> list[dict[str, object]]:
        async with db.session() as session:
            rows = (
                await session.execute(
                    select(OperatorAuditLog)
                    .where(OperatorAuditLog.guild_id == guild_id)
                    .order_by(OperatorAuditLog.id.desc())
                    .limit(25)
                )
            ).scalars().all()
            return [
                {
                    "id": r.id,
                    "actor_user_id": r.actor_user_id,
                    "prompt": r.prompt_text,
                    "status": r.status,
                    "snapshot_id": r.snapshot_id,
                }
                for r in rows
            ]

    return app
