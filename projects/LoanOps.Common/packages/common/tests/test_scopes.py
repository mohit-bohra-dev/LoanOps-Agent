"""Scopes allow-list tests."""

from packages.common.scopes import (
    EAKG_TOOL_NAMES,
    resolve_role_for_arm,
    role_has_direct_mcp_scopes,
    tools_for_role,
    tools_for_scopes,
)


def test_system_has_sse_and_docs_not_db() -> None:
    tools = tools_for_role("system")
    assert "search_sse_apis" in tools
    assert "call_sse_api" in tools
    assert "search_docs" in tools
    assert "get_customer_servicing_summary" not in tools
    assert "wiki_document_feature" not in tools
    assert "lookup_loan" not in tools


def test_eakg_read_includes_describe_and_search_code() -> None:
    tools = tools_for_scopes(["eakg.read"])
    assert "describe_application" in tools
    assert "search_code" in tools
    assert "describe_application" in EAKG_TOOL_NAMES
    assert "search_code" in EAKG_TOOL_NAMES


def test_customer_blocked_from_wiki() -> None:
    tools = tools_for_role("customer")
    assert "search_sse_apis" in tools
    assert "wiki_search_gitlab" not in tools
    assert "lookup_loan" not in tools


def test_dev_has_wiki() -> None:
    tools = tools_for_scopes(["wiki.gitlab", "sse.read"])
    assert "wiki_search_gitlab" in tools
    assert "call_sse_api" in tools


def test_helix_scopes_removed() -> None:
    tools = tools_for_scopes(["helix.read", "helix.draft"])
    assert tools == frozenset()


def test_resolve_role_for_arm_elevates_system_on_direct_mcp() -> None:
    assert role_has_direct_mcp_scopes("system") is False
    assert role_has_direct_mcp_scopes("dev") is True
    assert role_has_direct_mcp_scopes("pm") is True

    assert resolve_role_for_arm("system", "direct_mcp", elevate_direct_mcp=True) == "dev"
    assert resolve_role_for_arm("user", "direct_mcp", elevate_direct_mcp=True) == "dev"
    assert resolve_role_for_arm("pm", "direct_mcp", elevate_direct_mcp=True) == "pm"
    assert resolve_role_for_arm("dev", "direct_mcp", elevate_direct_mcp=True) == "dev"

    # Eval / explicit under-scoped role: no elevation
    assert resolve_role_for_arm("system", "direct_mcp", elevate_direct_mcp=False) == "system"
    assert resolve_role_for_arm("system", "graph", elevate_direct_mcp=True) == "system"
    assert resolve_role_for_arm("system", "default", elevate_direct_mcp=True) == "system"
