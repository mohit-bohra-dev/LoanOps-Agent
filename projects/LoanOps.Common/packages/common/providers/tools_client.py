"""Tools client provider protocol — re-exports from provider_contracts."""

from provider_contracts.tools_client import (
    AbstractToolsClientProvider as ToolsClientProvider,
)
from provider_contracts.tools_client import (
    CompositeToolsClientProvider,
    ToolCall,
    ToolDescriptor,
    ToolResult,
)

__all__ = [
    "CompositeToolsClientProvider",
    "ToolCall",
    "ToolDescriptor",
    "ToolResult",
    "ToolsClientProvider",
]
