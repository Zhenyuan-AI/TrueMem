"""Modular MCP Tool Schema Registry (apps/mcp_tools/)."""

from apps.mcp_tools.collab_schemas import COLLAB_TOOLS, TOOL_SCOPES as _BASE_TOOL_SCOPES
from apps.mcp_tools.core_schemas import CORE_TOOLS
from apps.mcp_tools.governance_schemas import GOVERNANCE_TOOL_SCOPES, GOVERNANCE_TOOLS

TOOLS = [*CORE_TOOLS, *COLLAB_TOOLS, *GOVERNANCE_TOOLS]
TOOL_SCOPES = {**_BASE_TOOL_SCOPES, **GOVERNANCE_TOOL_SCOPES}

__all__ = ["CORE_TOOLS", "COLLAB_TOOLS", "GOVERNANCE_TOOLS", "TOOLS", "TOOL_SCOPES"]
