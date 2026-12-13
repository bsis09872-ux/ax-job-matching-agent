"""Errors shared by MCP adapters. Messages never carry provider text or secrets."""


class BoundaryError(Exception):
    """Configuration, identity, content or scope validation failed."""


class MCPCallError(Exception):
    """An MCP operation failed; messages contain no provider response body."""
