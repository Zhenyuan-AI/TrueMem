"""Modular MCP Tool Schema Registry (apps/mcp_tools/)."""

from apps.mcp_tools.collab_schemas import COLLAB_TOOLS, TOOL_SCOPES
from apps.mcp_tools.core_schemas import CORE_TOOLS

TOOLS = [*CORE_TOOLS, *COLLAB_TOOLS]

__all__ = ["CORE_TOOLS", "COLLAB_TOOLS", "TOOLS", "TOOL_SCOPES"]
