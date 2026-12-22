"""Contract tests for CompositeToolsClientProvider (ADR-042)."""

from __future__ import annotations

import pytest

from packages.common.providers.tools_client import (
    CompositeToolsClientProvider,
    ToolCall,
    ToolDescriptor,
    ToolResult,
    ToolsClientProvider,
)


class _StubServer(ToolsClientProvider):
    def __init__(self, tools: list[str], *, fail_with: str | None = None) -> None:
        self._tools = tools
        self._fail_with = fail_with
        self.calls: list[ToolCall] = []

    async def list_tools(self) -> list[str]:
        if self._fail_with:
            raise RuntimeError(self._fail_with)
        return list(self._tools)

    async def list_tool_descriptors(self) -> list[ToolDescriptor]:
        if self._fail_with:
            raise RuntimeError(self._fail_with)
        return [ToolDescriptor(name=t, description=f"desc:{t}") for t in self._tools]

    async def call(self, tool: ToolCall) -> ToolResult:
        if self._fail_with:
            raise RuntimeError(self._fail_with)
        self.calls.append(tool)
        return ToolResult(tool_name=tool.tool_name, success=True, data={"text": f"ok:{tool.tool_name}"})


@pytest.mark.asyncio
async def test_composite_namespaces_external_tools() -> None:
    loanops = _StubServer(["search_capabilities", "find_similar_issues"])
    jira = _StubServer(["get_issue", "search_issues"])
    gitlab = _StubServer(["get_merge_request"])

    comp = CompositeToolsClientProvider(
        {"loanops": loanops, "jira": jira, "gitlab": gitlab}
    )

    tools = await comp.list_tools()
    assert tools == [
        "search_capabilities",
        "find_similar_issues",
        "jira.get_issue",
        "jira.search_issues",
        "gitlab.get_merge_request",
    ]
    assert comp.server_for_tool("jira.get_issue") == "jira"
    assert comp.server_for_tool("gitlab.get_merge_request") == "gitlab"
    assert comp.server_for_tool("search_capabilities") == "loanops"

    res = await comp.call(ToolCall(tool_name="jira.get_issue", parameters={"key": "ESC-1"}))
    assert res.success is True
    assert res.tool_name == "jira.get_issue"
    assert res.data["_server_id"] == "jira"
    assert jira.calls[0].tool_name == "get_issue"


@pytest.mark.asyncio
async def test_composite_fail_closed_raises_on_list() -> None:
    jira = _StubServer(["get_issue"], fail_with="connection refused")
    comp = CompositeToolsClientProvider(
        {"jira": jira},
        fail_closed_servers=frozenset({"jira"}),
    )
    with pytest.raises(RuntimeError, match="jira"):
        await comp.list_tools()


@pytest.mark.asyncio
async def test_composite_optional_server_degrades_gracefully() -> None:
    loanops = _StubServer(["search_capabilities"])
    jira = _StubServer(["get_issue"], fail_with="timeout")
    comp = CompositeToolsClientProvider({"loanops": loanops, "jira": jira})
    tools = await comp.list_tools()
    assert tools == ["search_capabilities"]
    assert "jira" in comp.server_errors
