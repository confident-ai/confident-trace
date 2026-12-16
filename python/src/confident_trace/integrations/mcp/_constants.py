"""Identifiers owned by the MCP Python SDK and the MCP semantic conventions."""

from typing import Final

DISTRIBUTION: Final = "mcp"
SCOPE_NAME: Final = "mcp-python-sdk"

METHOD_NAME: Final = "mcp.method.name"
SESSION_ID: Final = "mcp.session.id"
PROTOCOL_VERSION: Final = "mcp.protocol.version"
RESOURCE_URI: Final = "mcp.resource.uri"
JSONRPC_REQUEST_ID: Final = "jsonrpc.request.id"
RPC_STATUS_CODE: Final = "rpc.status_code"

TOOLS_CALL: Final = "tools/call"
PROMPTS_GET: Final = "prompts/get"
RESOURCE_METHODS: Final = frozenset(
    {"resources/read", "resources/subscribe", "resources/unsubscribe"}
)

NON_ERROR_CODES: Final = frozenset({-32700, -32600, -32601, -32602, -32002})
TOOL_ERROR: Final = "_OTHER"
