"""Contract tests for AbstractScmProvider implementations."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from provider_contracts.scm import (
    AbstractScmProvider,
    FixtureScmProvider,
    MergeRequestNote,
    MergeRequestRecord,
    MockScmProvider,
    ScmUnavailable,
)


def _sample_mrs() -> list[MergeRequestRecord]:
    return [
        MergeRequestRecord(
            id="MR-401",
            title="ESC-101: Use Decimal half-up in escrow annual analysis",
            description="Fixes ESC-101 rounding drift.",
            state="merged",
            web_url="https://gitlab.local/escrow/merge_requests/401",
            changed_files=("src/escrow/AnnualAnalysisController.cs",),
            notes=(
                MergeRequestNote(
                    id="n1",
                    author_role="reviewer-1",
                    body="Verified penny-exact rounding.",
                    created_at="2026-10-01T11:30:00Z",
                ),
            ),
            merged_at="2026-10-01T11:45:00Z",
        )
    ]


@pytest.mark.asyncio
async def test_mock_scm_contract() -> None:
    provider: AbstractScmProvider = MockScmProvider(_sample_mrs())
    mrs = await provider.find_merge_requests_for_issue("ESC-101")
    assert [m.id for m in mrs] == ["MR-401"]
    assert await provider.find_merge_requests_for_issue("ESC-10") == []

    mr = await provider.get_merge_request("mr-401")
    assert mr is not None
    assert mr.state == "merged"

    files = await provider.get_changed_files("MR-401")
    assert files == ["src/escrow/AnnualAnalysisController.cs"]
    assert await provider.get_changed_files("MR-999") == []


@pytest.mark.asyncio
async def test_fixture_scm_contract(tmp_path: Path) -> None:
    payload = [
        {
            "id": "MR-402",
            "title": "FEE-201: Invalidate fee cache on waiver",
            "description": "Resolves FEE-201 stale fee read.",
            "state": "merged",
            "web_url": "https://gitlab.local/fees/merge_requests/402",
            "changed_files": ["src/fees/FeeWorkflowController.cs"],
            "notes": [
                {
                    "id": "n1",
                    "author_role": "eng-2",
                    "body": "Added cache bust.",
                    "created_at": "2026-11-01T08:30:00Z",
                }
            ],
            "merged_at": "2026-11-01T08:45:00Z",
        }
    ]
    (tmp_path / "merge_requests.json").write_text(json.dumps(payload), encoding="utf-8")

    provider = FixtureScmProvider(tmp_path)
    mrs = await provider.find_merge_requests_for_issue("FEE-201")
    assert [m.id for m in mrs] == ["MR-402"]
    assert await provider.get_changed_files("MR-402") == ["src/fees/FeeWorkflowController.cs"]


@pytest.mark.asyncio
async def test_fixture_missing_dir_raises(tmp_path: Path) -> None:
    provider = FixtureScmProvider(tmp_path / "missing")
    with pytest.raises(ScmUnavailable):
        await provider.find_merge_requests_for_issue("ESC-101")
