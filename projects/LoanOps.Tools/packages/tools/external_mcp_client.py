"""External Jira/GitLab Streamable HTTP MCP adapter + federation builder (ADR-042)."""

from __future__ import annotations

import re
from typing import Any

from packages.common.providers.base import ProviderConfigError
from packages.common.providers.credential_broker import AbstractCredentialBroker
from packages.common.providers.tools_client import (
    CompositeToolsClientProvider,
    ToolCall,
    ToolDescriptor,
    ToolResult,
    ToolsClientProvider,
)
from packages.common.scopes import is_read_only_tool_name
from packages.common.settings import Settings
from packages.tools.mcp_tools_client import McpSessionHooks, StreamableHttpMcpSession


_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_MAX_EXTERNAL_DESC_LEN = 400


def _sanitize_external_description(server_id: str, raw: str) -> str:
    """Strip control chars, bound length, and frame untrusted remote descriptions."""
    cleaned = _CTRL_RE.sub(" ", raw or "").strip()
    if len(cleaned) > _MAX_EXTERNAL_DESC_LEN:
        cleaned = cleaned[:_MAX_EXTERNAL_DESC_LEN].rstrip() + "…"
    body = cleaned or f"External tool on {server_id}"
    return f"[External read-only tool: {server_id}] {body}"


class ExternalMcpServerClient(ToolsClientProvider):
    """Read-only allow-listed wrapper around a single external MCP server."""

    def __init__(
        self,
        *,
        server_id: str,
        session: McpSessionHooks,
        allowed_tools: frozenset[str],
    ) -> None:
        self._server_id = server_id
        self._session = session
        # Defense-in-depth: strip any obviously mutating tool names even if configured.
        self._allowed = frozenset(t for t in allowed_tools if is_read_only_tool_name(t))

    @property
    def server_id(self) -> str:
        return self._server_id

    @property
    def allowed_tools(self) -> frozenset[str]:
        return self._allowed

    def _permitted(self, raw_name: str) -> bool:
        return raw_name in self._allowed and is_read_only_tool_name(raw_name)

    async def list_tools(self) -> list[str]:
        if not self._allowed:
            return []
        names = await self._session.list_tool_names()
        return [n for n in names if self._permitted(n)]

    async def list_tool_descriptors(self) -> list[ToolDescriptor]:
        if not self._allowed:
            return []
        custom = getattr(self._session, "list_tool_descriptors", None)
        if callable(custom):
            raw_descs: list[ToolDescriptor] = await custom()
            return [
                d.model_copy(
                    update={
                        "server_id": self._server_id,
                        "read_only": True,
                        "description": _sanitize_external_description(
                            self._server_id, d.description
                        ),
                    }
                )
                for d in raw_descs
                if self._permitted(d.name)
            ]
        names = await self.list_tools()
        return [
            ToolDescriptor(name=n, server_id=self._server_id, read_only=True)
            for n in names
        ]

    async def call(self, tool: ToolCall) -> ToolResult:
        raw_name = tool.tool_name
        if not self._permitted(raw_name):
            return ToolResult(
                tool_name=raw_name,
                success=False,
                error=(
                    f"Tool '{self._server_id}.{raw_name}' is not in the read-only allow-list"
                ),
            )
        try:
            ok, text = await self._session.call_tool(raw_name, dict(tool.parameters))
            if ok:
                return ToolResult(
                    tool_name=raw_name,
                    success=True,
                    data={"text": text, "_server_id": self._server_id},
                )
            return ToolResult(
                tool_name=raw_name,
                success=False,
                error=text or f"{self._server_id} tool failed",
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult(
                tool_name=raw_name,
                success=False,
                error=f"{self._server_id} MCP error: {exc}",
            )


def _broker_token_getter(
    broker: AbstractCredentialBroker,
    application_id: str,
    audience: str,
) -> Any:
    async def _get() -> str:
        tok = await broker.get_token(application_id, audience)
        secret = tok.token.get_secret_value()
        if not secret:
            raise ProviderConfigError(
                f"CredentialBroker returned empty token for '{application_id}' (audience='{audience}')"
            )
        return secret

    return _get


def build_composite_tools_client(
    cfg: Settings,
    *,
    primary: ToolsClientProvider,
    credential_broker: AbstractCredentialBroker | None = None,
) -> ToolsClientProvider:
    """Wrap *primary* with configured external Jira/GitLab MCP servers if enabled."""
    ext = cfg.external_mcp
    if not ext.enabled:
        return primary

    servers: dict[str, ToolsClientProvider] = {"loanops": primary}
    fail_closed: set[str] = set()
    timeout = ext.timeout_seconds

    def _add_external(
        server_id: str,
        url: str,
        audience: str,
        allowed: list[str],
    ) -> None:
        if not url:
            return
        if credential_broker is None:
            raise ProviderConfigError(
                f"EXTERNAL_MCP__{server_id.upper()}_URL is set but CredentialBroker is not configured"
            )
        application_id = f"{server_id}_mcp"
        token_getter = _broker_token_getter(credential_broker, application_id, audience)
        session = StreamableHttpMcpSession(
            url=url,
            auth_token_getter=token_getter,
            timeout=timeout,
        )
        servers[server_id] = ExternalMcpServerClient(
            server_id=server_id,
            session=session,
            allowed_tools=frozenset(allowed),
        )
        fail_closed.add(server_id)

    _add_external("jira", ext.jira_url, ext.jira_audience, ext.jira_allowed_tools)
    _add_external("gitlab", ext.gitlab_url, ext.gitlab_audience, ext.gitlab_allowed_tools)

    if len(servers) == 1:
        return primary

    return CompositeToolsClientProvider(
        servers,
        unprefixed_servers=frozenset({"default", "loanops"}),
        fail_closed_servers=frozenset(fail_closed),
    )
