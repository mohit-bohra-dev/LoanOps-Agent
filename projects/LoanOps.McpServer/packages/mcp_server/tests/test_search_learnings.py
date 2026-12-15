"""Tests for search_learnings MCP tool scopes, read-only policy, and approved-only filter."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from packages.common.scopes import EAKG_TOOL_NAMES, tools_for_role
from packages.common.providers.testing import FakeGraphStore
from packages.common.settings import Settings
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.learnings import (
    LearningContext,
    LearningEvidence,
    LearningSubmissionPayload,
    submit_learning,
    update_learning_review_state,
)
from packages.mcp_server.policy import _READ_ONLY_TOOLS, PolicyError, assert_tool_allowed
from packages.tools.eakg_tools import dispatch_eakg_tool


def test_search_learnings_scope_and_read_only_policy() -> None:
    assert "search_learnings" in EAKG_TOOL_NAMES
    assert "search_learnings" in _READ_ONLY_TOOLS
    assert "search_learnings" in tools_for_role("dev")
    assert "search_learnings" not in tools_for_role("customer")

    assert_tool_allowed("search_learnings", tools_for_role("dev"))
    with pytest.raises(PolicyError):
        assert_tool_allowed("search_learnings", tools_for_role("customer"))


@pytest.mark.asyncio
async def test_dispatch_search_learnings_approved_only(tmp_path: Path) -> None:
    graph_store = FakeGraphStore()
    arts = FileEakgArtifactStore(tmp_path / "arts", registry_path=tmp_path / "registry.json")
    settings = Settings()

    rec = await submit_learning(
        LearningSubmissionPayload(
            kind="general",
            title="Use FakeGraphStore in unit tests",
            problem="Live Fuseki not needed in CI",
            solution="Inject FakeGraphStore into graph_store param",
            developer_confirmed=True,
            evidence=[LearningEvidence(kind="git_commit", ref="1234567", commit_sha="1234567")],
            context=LearningContext(repository_id="LoanOps-Agent", submitted_by="dev-alice"),
        ),
        artifact_store=arts,
        graph_store=graph_store,
    )

    # Pending -> abstained
    raw_before = await dispatch_eakg_tool(
        "search_learnings",
        {"query": "FakeGraphStore unit tests"},
        settings=settings,
        graph_store=graph_store,
    )
    assert json.loads(raw_before)["abstained"] is True

    # Approved -> returned with citations
    await update_learning_review_state(graph_store, rec.learning_id, "approved")
    raw_after = await dispatch_eakg_tool(
        "search_learnings",
        {"query": "FakeGraphStore unit tests"},
        settings=settings,
        graph_store=graph_store,
    )
    parsed = json.loads(raw_after)
    assert parsed["abstained"] is False
    assert parsed["results"][0]["learning_id"] == rec.learning_id
    assert f"learning:{rec.learning_id}" in parsed["results"][0]["citations"]
