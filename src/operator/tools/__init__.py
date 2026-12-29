"""Combined 72-tool handler registry."""

from __future__ import annotations

from src.operator.tools.channels import CHANNEL_HANDLERS
from src.operator.tools.common import ExecutionContext, ToolHandler, ToolResult
from src.operator.tools.configs_workflows import CONFIG_WORKFLOW_HANDLERS
from src.operator.tools.moderation import MOD_AND_GUILD_HANDLERS
from src.operator.tools.roles import ROLE_AND_MSG_HANDLERS
from src.operator.tools.systems import SPEECH_AND_SYSTEM_HANDLERS

TOOL_HANDLERS: dict[str, ToolHandler] = {
    **CHANNEL_HANDLERS,
    **ROLE_AND_MSG_HANDLERS,
    **MOD_AND_GUILD_HANDLERS,
    **CONFIG_WORKFLOW_HANDLERS,
    **SPEECH_AND_SYSTEM_HANDLERS,
}

__all__ = ["ExecutionContext", "TOOL_HANDLERS", "ToolHandler", "ToolResult"]
