"""Policy and scope tests for find_similar_issues and query_sop_knowledge."""

from __future__ import annotations

import pytest

from packages.common.scopes import tools_for_role
from packages.mcp_server.policy import PolicyError, assert_tool_allowed


def test_find_similar_issues_allowed_for_eakg_read_roles() -> None:
    for role in ("system", "dev", "pm", "user"):
        allowed = tools_for_role(role)
        assert "find_similar_issues" in allowed
        assert_tool_allowed("find_similar_issues", allowed)


def test_find_similar_issues_denied_for_non_scoped_role() -> None:
    allowed = tools_for_role("customer")
    assert "find_similar_issues" not in allowed
    with pytest.raises(PolicyError):
        assert_tool_allowed("find_similar_issues", allowed)


def test_query_sop_knowledge_in_read_only_tools() -> None:
    # Verify query_sop_knowledge is no longer blocked by _READ_ONLY_TOOLS when in scope
    assert_tool_allowed("query_sop_knowledge", frozenset({"query_sop_knowledge"}))
