"""Tests for learnings domain module: evidence gate, scrub, dedupe, isolation, search."""

from __future__ import annotations

from pathlib import Path

import pytest

from packages.common.providers.issue_tracker import FixtureIssueTrackerProvider
from packages.common.providers.scm import FixtureScmProvider
from packages.common.providers.pii import PiiProvider, PiiResult
from packages.common.providers.testing import FakeGraphStore
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.learnings import (
    ExternalLink,
    LearningContext,
    LearningEvidence,
    LearningSubmissionPayload,
    extract_learning_from_context,
    search_learnings,
    submit_learning,
    update_learning_review_state,
)
from packages.eakg.past_experience import find_similar_issues, ingest_past_experience


class _StubPiiProvider(PiiProvider):
    async def anonymise(self, text: str) -> PiiResult:
        return PiiResult(
            original=text,
            anonymised=text.replace("jane.doe@example.com", "<EMAIL_ADDRESS>"),
        )


@pytest.mark.asyncio
async def test_evidence_validation_and_secret_pii_scrub(tmp_path: Path) -> None:
    graph_store = FakeGraphStore()
    arts = FileEakgArtifactStore(tmp_path / "arts", registry_path=tmp_path / "registry.json")
    pii = _StubPiiProvider()

    payload = LearningSubmissionPayload(
        kind="fix",
        title="Fix escrow rounding Token Bearer secret123456",
        problem="Shortage off by 1 cent for jane.doe@example.com",
        root_cause="Truncated before rounding",
        solution="Use HALF_UP rounding",
        prevention_rule="Always round at final step",
        developer_confirmed=True,
        source_excerpts={
            "transcript:assistant#L1": "We observed HalfUp rounding fixed the 1-cent escrow shortage."
        },
        evidence=[
            LearningEvidence(
                kind="transcript_quote",
                ref="transcript:assistant#L1",
                quote="HalfUp rounding fixed the 1-cent escrow shortage",
            ),
            LearningEvidence(
                kind="transcript_quote",
                ref="transcript:assistant#L1",
                quote="This fabricated quote does not exist anywhere",
            ),
            LearningEvidence(
                kind="git_commit",
                ref="abc1234",
                commit_sha="abc1234def",
            ),
        ],
        context=LearningContext(
            session_id="sess-1",
            repository_id="escrow-service",
            branch="fix/LOAN-101-rounding",
            commit_sha="abc1234def",
            submitted_by="dev-alice",
            transcript_available=True,
            references=[
                ExternalLink(
                    kind="jira",
                    key="LOAN-101",
                    url="https://jira.example.com/browse/LOAN-101",
                ),
                ExternalLink(
                    kind="merge_request",
                    key="!42",
                    url="https://gitlab.example.com/mr/42",
                ),
            ],
        ),
    )

    candidate, dupes, ev_status = await extract_learning_from_context(
        payload,
        graph_store=graph_store,
        pii_provider=pii,
    )
    assert dupes == []
    assert ev_status == "partial"
    assert "secret123456" not in candidate.title
    assert "jane.doe@example.com" not in candidate.problem
    assert candidate.evidence[0].verified is True
    assert candidate.evidence[1].verified is False
    assert candidate.evidence[1].hypothesis is True
    assert candidate.evidence[2].verified is True

    rec = await submit_learning(
        payload,
        artifact_store=arts,
        graph_store=graph_store,
        pii_provider=pii,
    )
    assert rec.review_state == "pending_review"
    assert "jira:LOAN-101" in rec.citations
    assert "gitlab:!42" in rec.citations

    # Replay with same content deduplicates
    replay = await submit_learning(
        payload,
        artifact_store=arts,
        graph_store=graph_store,
        pii_provider=pii,
    )
    assert replay.deduplicated is True
    assert replay.learning_id == rec.learning_id


@pytest.mark.asyncio
async def test_learnings_isolated_from_past_experience_and_approved_only(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[5]
    graph_store = FakeGraphStore()
    arts = FileEakgArtifactStore(tmp_path / "arts", registry_path=tmp_path / "registry.json")

    payload = LearningSubmissionPayload(
        kind="fix",
        title="Escrow annual analysis rounding fix",
        problem="Off by 1 cent in escrow annual analysis",
        root_cause="Integer truncation",
        solution="Apply Decimal HALF_UP",
        prevention_rule="Add cent-level unit test",
        developer_confirmed=True,
        evidence=[LearningEvidence(kind="git_commit", ref="deadbeef", commit_sha="deadbeef")],
        context=LearningContext(
            repository_id="escrow-service",
            submitted_by="dev-alice",
            references=[ExternalLink(kind="jira", key="ESC-999")],
        ),
    )
    rec = await submit_learning(payload, artifact_store=arts, graph_store=graph_store)

    # Hidden before approval
    hidden = await search_learnings("escrow annual analysis rounding", graph_store=graph_store)
    assert hidden.abstained is True

    # Visible when include_unapproved=True
    unapproved = await search_learnings(
        "escrow annual analysis rounding", graph_store=graph_store, include_unapproved=True
    )
    assert unapproved.abstained is False
    assert unapproved.results[0].learning_id == rec.learning_id

    # Approve in GraphStore
    await update_learning_review_state(
        graph_store, rec.learning_id, "approved", reviewer="steward-bob"
    )

    # Run ingest_past_experience (replace_named_graph on past-experience) — must NOT wipe learnings
    issue_tracker = FixtureIssueTrackerProvider(root / "data/fixtures/jira")
    scm = FixtureScmProvider(root / "data/fixtures/gitlab")
    await ingest_past_experience(issue_tracker, scm, graph_store)

    approved = await search_learnings("escrow annual analysis rounding", graph_store=graph_store)
    assert approved.abstained is False
    assert approved.results[0].learning_id == rec.learning_id
    assert approved.results[0].references[0].key == "ESC-999"

    # Merged into find_similar_issues as entry_type="learning"
    similar = await find_similar_issues(
        "escrow annual analysis rounding", graph_store=graph_store, top_k=10
    )
    assert similar.abstained is False
    assert any(
        m.entry_type == "learning" and m.issue_key == rec.learning_id
        for m in similar.results
    )
