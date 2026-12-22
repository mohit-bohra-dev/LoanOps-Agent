"""Composite tools client provider for multi-server MCP federation (ADR-042)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ._base import AbstractToolsClientProvider, ToolCall, ToolResult


class ToolDescriptor(BaseModel):
    """Metadata describing a federated tool and its owning server."""

    name: str
    description: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)
    server_id: str = "default"
    read_only: bool = True


class CompositeToolsClientProvider(AbstractToolsClientProvider):
    """Federate multiple ``AbstractToolsClientProvider`` instances behind one contract.

    Tools from the ``"default"`` server (or any server listed in
    ``unprefixed_servers``) keep their original names. Tools from all other
    servers are namespaced as ``"{server_id}.{tool_name}"`` to avoid collisions.
    """

    def __init__(
        self,
        servers: dict[str, AbstractToolsClientProvider],
        *,
        unprefixed_servers: frozenset[str] = frozenset({"default", "loanops"}),
        fail_closed_servers: frozenset[str] = frozenset(),
        server_errors: dict[str, str] | None = None,
    ) -> None:
        self._servers: dict[str, AbstractToolsClientProvider] = dict(servers)
        self._unprefixed = unprefixed_servers
        self._fail_closed = fail_closed_servers
        self._server_errors: dict[str, str] = dict(server_errors or {})

    @property
    def server_ids(self) -> tuple[str, ...]:
        """Return configured server identifiers."""
        return tuple(self._servers.keys())

    @property
    def server_errors(self) -> dict[str, str]:
        """Return initialization errors recorded per server id."""
        return dict(self._server_errors)

    def _qualify(self, server_id: str, raw_name: str) -> str:
        if server_id in self._unprefixed:
            return raw_name
        prefix = f"{server_id}."
        return raw_name if raw_name.startswith(prefix) else f"{prefix}{raw_name}"

    def _resolve(self, qualified_name: str) -> tuple[str, AbstractToolsClientProvider, str] | None:
        if "." in qualified_name:
            prefix, raw_name = qualified_name.split(".", 1)
            if prefix in self._servers and prefix not in self._unprefixed:
                return prefix, self._servers[prefix], raw_name
        for server_id in self._unprefixed:
            if server_id in self._servers:
                return server_id, self._servers[server_id], qualified_name
        return None

    async def list_tools(self) -> list[str]:
        names: list[str] = []
        seen: set[str] = set()
        for server_id, client in self._servers.items():
            try:
                server_tools = await client.list_tools()
            except Exception as exc:  # noqa: BLE001
                self._server_errors[server_id] = str(exc)
                if server_id in self._fail_closed:
                    raise RuntimeError(
                        f"MCP server '{server_id}' unreachable: {exc}"
                    ) from exc
                continue
            for raw in server_tools:
                qualified = self._qualify(server_id, raw)
                if qualified not in seen:
                    seen.add(qualified)
                    names.append(qualified)
        return names

    async def list_tool_descriptors(self) -> list[ToolDescriptor]:
        """Return descriptors for all tools across federated servers."""
        descriptors: list[ToolDescriptor] = []
        seen: set[str] = set()
        for server_id, client in self._servers.items():
            custom = getattr(client, "list_tool_descriptors", None)
            if callable(custom):
                try:
                    raw_descs = await custom()
                except Exception as exc:  # noqa: BLE001
                    self._server_errors[server_id] = str(exc)
                    if server_id in self._fail_closed:
                        raise RuntimeError(
                            f"MCP server '{server_id}' unreachable: {exc}"
                        ) from exc
                    continue
                for desc in raw_descs:
                    qname = self._qualify(server_id, desc.name)
                    if qname not in seen:
                        seen.add(qname)
                        descriptors.append(
                            desc.model_copy(update={"name": qname, "server_id": server_id})
                        )
                continue
            try:
                tool_names = await client.list_tools()
            except Exception as exc:  # noqa: BLE001
                self._server_errors[server_id] = str(exc)
                if server_id in self._fail_closed:
                    raise RuntimeError(
                        f"MCP server '{server_id}' unreachable: {exc}"
                    ) from exc
                continue
            for raw in tool_names:
                qname = self._qualify(server_id, raw)
                if qname not in seen:
                    seen.add(qname)
                    descriptors.append(
                        ToolDescriptor(name=qname, server_id=server_id, read_only=True)
                    )
        return descriptors

    def server_for_tool(self, name: str) -> str | None:
        """Return the owning server id for a qualified tool name."""
        resolved = self._resolve(name)
        return resolved[0] if resolved is not None else None

    async def call(self, tool: ToolCall) -> ToolResult:
        resolved = self._resolve(tool.tool_name)
        if resolved is None:
            return ToolResult(
                tool_name=tool.tool_name,
                success=False,
                error=f"No federated MCP server owns tool '{tool.tool_name}'",
            )
        server_id, client, raw_name = resolved
        if server_id in self._server_errors and server_id in self._fail_closed:
            return ToolResult(
                tool_name=tool.tool_name,
                success=False,
                error=f"MCP server '{server_id}' unavailable: {self._server_errors[server_id]}",
            )
        try:
            result = await client.call(ToolCall(tool_name=raw_name, parameters=dict(tool.parameters)))
            data = dict(result.data)
            data.setdefault("_server_id", server_id)
            return result.model_copy(update={"tool_name": tool.tool_name, "data": data})
        except Exception as exc:  # noqa: BLE001
            self._server_errors[server_id] = str(exc)
            return ToolResult(
                tool_name=tool.tool_name,
                success=False,
                error=f"MCP server '{server_id}' call failed: {exc}",
            )
