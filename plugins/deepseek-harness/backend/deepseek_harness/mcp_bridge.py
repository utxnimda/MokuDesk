"""DeepSeek Harness defaults for the independently bundled MokuDesk bridge."""
from mokudesk_webapp.mcp_bridge import (
    HOST_META_LIST_MODULES,
    HOST_META_OPEN_MODULE,
    McpToolBridge as WebAppMcpBridge,
    validate_tool_catalog,
)

__all__ = ["McpToolBridge", "HOST_META_LIST_MODULES", "HOST_META_OPEN_MODULE", "validate_tool_catalog"]


class McpToolBridge(WebAppMcpBridge):
    def __init__(self, version: str = "0.4.0"):
        super().__init__(version, label="DeepSeek Harness", thread_name="dsh-mcp-bridge")
