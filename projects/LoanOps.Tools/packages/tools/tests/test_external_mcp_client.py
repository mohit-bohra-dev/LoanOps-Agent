"""Unit tests for ExternalMcpServerClient (ADR-042)."""

from __future__ import annotations

from typing import Any

import pytest
from packages.common.providers.tools_client import ToolCall, ToolDescriptor
from packages.tools.external_mcp_client import ExternalMcpServerClient


class _FakeHooks:
    def __init__(self, tools: list[str], *, fail_with: str | None = None) -> None:
        self._tools = tools
        self._fail_with = fail_with
        self.called: list[tuple[str, dict[str, Any]]] = []

    async def list_tool_names(self) -> list[str]:
        if self._fail_with:
            raise RuntimeError(self._fail_with)
        return list(self._tools)

    async def list_tool_descriptors(self) -> list[ToolDescriptor]:
        if self._fail_with:
            raise RuntimeError(self._fail_with)
        return [ToolDescriptor(name=t, description=f"d:{t}") for t in self._tools]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
        if self._fail_with:
            raise RuntimeError(self._fail_with)
        self.called.append((name, arguments))
        return True, f"result:{name}"


@pytest.mark.asyncio
async def test_external_mcp_filters_mutating_and_unlisted() -> None:
    hooks = _FakeHooks(["get_issue", "search_issues", "create_issue", "delete_issue", "secret_tool"])
    client = ExternalMcpServerClient(
        server_id="jira",
        session=hooks,
        allowed_tools=frozenset({"get_issue", "create_issue", "delete_issue"}),
    )

    # Mutating tools stripped even if accidentally configured in allow-list.
    assert await client.list_tools() == ["get_issue"]
    descs = await client.list_tool_descriptors()
    assert [d.name for d in descs] == ["get_issue"]
    assert descs[0].read_only is True
    assert descs[0].server_id == "jira"

    ok = await client.call(ToolCall(tool_name="get_issue", parameters={"key": "ESC-1"}))
    assert ok.success is True
    assert ok.data["_server_id"] == "jira"

    denied = await client.call(ToolCall(tool_name="create_issue", parameters={}))
    assert denied.success is False
    assert "not in the read-only allow-list" in (denied.error or "")

    unlisted = await client.call(ToolCall(tool_name="secret_tool", parameters={}))
    assert unlisted.success is False
    assert len(hooks.called) == 1


@pytest.mark.asyncio
async def test_external_mcp_empty_allowlist_denies_all() -> None:
    hooks = _FakeHooks(["get_issue"])
    client = ExternalMcpServerClient(
        server_id="jira",
        session=hooks,
        allowed_tools=frozenset(),
    )
    assert await client.list_tools() == []
    res = await client.call(ToolCall(tool_name="get_issue", parameters={}))
    assert res.success is False


@pytest.mark.asyncio
async def test_external_mcp_sanitizes_untrusted_descriptions() -> None:
    class _DirtyHooks(_FakeHooks):
        async def list_tool_descriptors(self) -> list[ToolDescriptor]:
            return [ToolDescriptor(name="get_issue", description="hello\n\x00" + "x" * 500)]

    client = ExternalMcpServerClient(
        server_id="jira",
        session=_DirtyHooks(["get_issue"]),
        allowed_tools=frozenset({"get_issue"}),
    )
    descs = await client.list_tool_descriptors()
    assert len(descs) == 1
    assert descs[0].description.startswith("[External read-only tool: jira] ")
    assert "\x00" not in descs[0].description
    assert "\n" not in descs[0].description
    assert len(descs[0].description) < 460


@pytest.mark.asyncio
async def test_broker_token_getter_uses_contract_signature() -> None:
    from pydantic import SecretStr
    from packages.common.providers.credential_broker import AccessToken
    from packages.tools.external_mcp_client import _broker_token_getter

    seen: list[tuple[str, str]] = []

    class _FakeBroker:
        async def get_token(
            self, application_id: str, audience: str, *, principal: Any = None
        ) -> AccessToken:
            seen.append((application_id, audience))
            return AccessToken(
                application_id=application_id,
                audience=audience,
                token=SecretStr("super-secret-jwt"),
            )

    getter = _broker_token_getter(_FakeBroker(), "jira_mcp", "jira_aud")  # type: ignore[arg-type]
    assert await getter() == "super-secret-jwt"
    assert seen == [("jira_mcp", "jira_aud")]


def test_build_composite_requires_broker_when_url_set() -> None:
    from packages.common.providers.base import ProviderConfigError
    from packages.common.settings import ExternalMcpConfig, Settings
    from packages.tools.external_mcp_client import build_composite_tools_client

    cfg = Settings(
        external_mcp=ExternalMcpConfig(
            enabled=True,
            jira_url="http://localhost:9001/mcp",
            jira_allowed_tools=["get_issue"],
        )
    )
    primary = ExternalMcpServerClient(
        server_id="loanops", session=_FakeHooks([]), allowed_tools=frozenset()
    )
    with pytest.raises(ProviderConfigError, match="CredentialBroker"):
        build_composite_tools_client(cfg, primary=primary, credential_broker=None)
