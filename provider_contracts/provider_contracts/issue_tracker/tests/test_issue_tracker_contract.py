"""Contract tests for AbstractIssueTrackerProvider implementations."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from provider_contracts.issue_tracker import (
    AbstractIssueTrackerProvider,
    FixtureIssueTrackerProvider,
    IssueComment,
    IssueRecord,
    IssueTrackerUnavailable,
    MockIssueTrackerProvider,
)


def _sample_issues() -> list[IssueRecord]:
    return [
        IssueRecord(
            key="ESC-101",
            summary="Escrow rounding off by 1 cent",
            description="Annual analysis rounds monthly shortage prematurely.",
            status="Resolved",
            resolution="Fixed",
            app_hint="escrow",
            environment="prod",
            resolved_at="2026-10-01T12:00:00Z",
            comments=(
                IssueComment(
                    id="c1",
                    author_role="eng-1",
                    body="Root cause: intermediate float rounding.",
                    created_at="2026-10-01T10:00:00Z",
                ),
            ),
        ),
        IssueRecord(
            key="ESC-102",
            summary="Open escrow UI alignment bug",
            description="Not yet resolved.",
            status="Open",
            app_hint="escrow",
        ),
    ]


@pytest.mark.asyncio
async def test_mock_issue_tracker_contract() -> None:
    provider: AbstractIssueTrackerProvider = MockIssueTrackerProvider(_sample_issues())
    resolved = await provider.search_resolved_issues()
    assert [i.key for i in resolved] == ["ESC-101"]

    by_query = await provider.search_resolved_issues("rounding")
    assert [i.key for i in by_query] == ["ESC-101"]

    open_issue = await provider.get_issue("esc-102")
    assert open_issue is not None
    assert open_issue.status == "Open"
    assert await provider.get_issue("NOPE-999") is None


@pytest.mark.asyncio
async def test_fixture_issue_tracker_contract(tmp_path: Path) -> None:
    payload = [
        {
            "key": "FEE-201",
            "summary": "Late fee cache stale after waiver",
            "description": "Waiver endpoint did not invalidate fee cache.",
            "status": "Resolved",
            "resolution": "Fixed",
            "app_hint": "fees",
            "resolved_at": "2026-11-01T09:00:00Z",
            "comments": [
                {
                    "id": "c1",
                    "author_role": "eng-2",
                    "body": "Cache key lacked tenant version.",
                    "created_at": "2026-11-01T08:00:00Z",
                }
            ],
        },
        {
            "key": "FEE-202",
            "summary": "Open fee report issue",
            "description": "Still open.",
            "status": "Open",
        },
    ]
    (tmp_path / "issues.json").write_text(json.dumps(payload), encoding="utf-8")

    provider = FixtureIssueTrackerProvider(tmp_path)
    resolved = await provider.search_resolved_issues()
    assert [i.key for i in resolved] == ["FEE-201"]
    assert resolved[0].comments[0].body == "Cache key lacked tenant version."
    assert await provider.get_issue("FEE-202") is not None


@pytest.mark.asyncio
async def test_fixture_missing_dir_raises(tmp_path: Path) -> None:
    provider = FixtureIssueTrackerProvider(tmp_path / "missing")
    with pytest.raises(IssueTrackerUnavailable):
        await provider.search_resolved_issues()
