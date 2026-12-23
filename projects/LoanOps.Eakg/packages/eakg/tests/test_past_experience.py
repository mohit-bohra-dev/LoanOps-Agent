"""Tests for past-experience ingestion, quoted-source gate, ranking, and abstention."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from packages.common.providers.chat import LLMResponse
from packages.common.providers.issue_tracker import FixtureIssueTrackerProvider, IssueComment, IssueRecord
from packages.common.providers.scm import FixtureScmProvider, MergeRequestRecord
from packages.common.providers.testing import FakeGraphStore, MockIssueTrackerProvider, MockLLMProvider, MockScmProvider
from packages.eakg.past_experience import (
    EAKG_CAP_NS,
    CapabilityRef,
    extract_root_cause_and_learning,
    find_similar_issues,
    ingest_past_experience,
    match_files_to_capabilities,
    verify_quoted_span,
)


@pytest.mark.asyncio
async def test_ingest_and_query_fixtures_end_to_end() -> None:
    root = Path(__file__).resolve().parents[5]
    issue_tracker = FixtureIssueTrackerProvider(root / "data/fixtures/jira")
    scm = FixtureScmProvider(root / "data/fixtures/gitlab")
    graph_store = FakeGraphStore()

    counts = await ingest_past_experience(
        issue_tracker,
        scm,
        graph_store,
        include_open=False,
        jira_project_to_gitlab={"ESC": ["10"], "FEE": ["20"]},
    )
    assert counts["issues"] == 6  # 6 resolved; ESC-104 is Open
    assert counts["merge_requests"] == 5  # ESC-103 has no MR
    assert counts["root_causes"] == 5  # FEE-202 has no root cause

    # 1. Rounding query -> ESC-101 & ESC-102
    res = await find_similar_issues(
        "Escrow annual analysis shortage off by 1 cent rounding",
        graph_store=graph_store,
        include_open=False,
    )
    assert res.abstained is False
    keys = [m.issue_key for m in res.results]
    assert "ESC-101" in keys
    assert "ESC-102" in keys
    top = res.results[0]
    assert any(c.startswith("jira:") for c in top.citations)
    assert any(c.startswith("gitlab:") for c in top.citations)
    assert any(c.startswith("eakg:") for c in top.citations)

    # Check reviewed vs auto flag
    esc101 = next(m for m in res.results if m.issue_key == "ESC-101")
    esc102 = next(m for m in res.results if m.issue_key == "ESC-102")
    assert esc101.root_cause is not None and esc101.root_cause["review_state"] == "reviewed"
    assert esc101.root_cause["review_note"] is None
    assert esc102.root_cause is not None and esc102.root_cause["review_state"] == "auto"
    assert esc102.root_cause["review_note"] == "not reviewed"


@pytest.mark.asyncio
async def test_no_linked_mr_and_abstain_cases() -> None:
    root = Path(__file__).resolve().parents[5]
    issue_tracker = FixtureIssueTrackerProvider(root / "data/fixtures/jira")
    scm = FixtureScmProvider(root / "data/fixtures/gitlab")
    graph_store = FakeGraphStore()
    await ingest_past_experience(issue_tracker, scm, graph_store, include_open=False)

    # Bug with no linked MR (ESC-103) still surfaces with mr_status=no_linked_mr
    no_mr = await find_similar_issues(
        "SecretsManager ClearCache returns 500 when cache key absent",
        graph_store=graph_store,
        include_open=False,
    )
    assert no_mr.abstained is False
    esc103 = next(m for m in no_mr.results if m.issue_key == "ESC-103")
    assert esc103.merge_requests == ()
    assert esc103.mr_status == "no_linked_mr"

    # Abstention case: disaster-relief webhook timeout (matches ESC-104 Open, no resolved precedent)
    abstain = await find_similar_issues(
        "disaster-relief escrow deferral webhook timeout on partner gateway",
        graph_store=graph_store,
        include_open=False,
    )
    assert abstain.abstained is True
    assert abstain.results == ()


@pytest.mark.asyncio
async def test_find_similar_without_capability_id_uses_graph_caps() -> None:
    """Ingested app caps (e.g. SSCSP) match from query text alone — no capability_id."""
    from packages.common.providers.graph_store import named_graph_iri
    from packages.eakg.past_experience import EAKG_CAP_NS, PAST_GRAPH_NAME, PAST_NS

    store = FakeGraphStore()
    cap_iri = f"{EAKG_CAP_NS}sscsp/primary-contact"
    turtle = f"""
@prefix past: <{PAST_NS}> .
<https://loanops.local/ontology/past#issue/sef-999> a past:Issue ;
  past:issueKey "SEF-999" ;
  past:summary "SSCSP primary contact owner missing on org" ;
  past:description "OrganizationContact primary owner blank after client setup" ;
  past:status "Done" ;
  past:affects <{cap_iri}> ;
  past:capabilityLabel "sscsp/primary-contact" .
"""
    await store.replace_named_graph(named_graph_iri(PAST_GRAPH_NAME), turtle)

    res = await find_similar_issues(
        "SSCSP primary contact organization owner missing",
        graph_store=store,
    )
    assert res.abstained is False
    assert any(m.issue_key == "SEF-999" for m in res.results)
    assert any("sscsp" in c for c in res.matched_capabilities)


@pytest.mark.asyncio
async def test_quoted_source_gate_rejects_paraphrase() -> None:
    issue = IssueRecord(
        key="TEST-1",
        summary="Test bug",
        description="Fee calculation failed on null tax.",
        status="Resolved",
        comments=(
            IssueComment(
                id="comment-1",
                author_role="eng-1",
                body="Null tax rate caused ZeroDivisionError in fee calculator.",
                created_at="2026-10-01T00:00:00Z",
            ),
        ),
    )
    mrs: list[MergeRequestRecord] = []

    class _StubLLM(MockLLMProvider):
        def __init__(self, payload: dict[str, object]) -> None:
            self._payload = payload

        async def complete(  # type: ignore[override]
            self,
            prompt: str,
            **kwargs: object,
        ) -> LLMResponse:
            return LLMResponse(content=json.dumps(self._payload), model="mock")

    # Paraphrased span -> must be rejected
    bad_llm = _StubLLM(
        {
            "root_cause": {
                "summary": "Missing null check",
                "category": "null-safety",
                "sourceRef": "jira:TEST-1#comment-1",
                "sourceSpan": "Paraphrased text not in source",
            },
            "learning": {
                "lesson": "Check for null.",
                "preventionRule": "Validate tax rate.",
                "sourceRef": "jira:TEST-1#comment-1",
                "sourceSpan": "Paraphrased text not in source",
            },
        }
    )
    rc, learn = await extract_root_cause_and_learning(issue, mrs, chat_provider=bad_llm)
    assert rc is None
    assert learn is None

    # Verbatim span -> accepted with reviewState=auto
    good_llm = _StubLLM(
        {
            "root_cause": {
                "summary": "Null tax rate caused ZeroDivisionError",
                "category": "null-safety",
                "sourceRef": "jira:TEST-1#comment-1",
                "sourceSpan": "Null tax rate caused ZeroDivisionError in fee calculator.",
            }
        }
    )
    rc2, _ = await extract_root_cause_and_learning(issue, mrs, chat_provider=good_llm)
    assert rc2 is not None
    assert rc2.review_state == "auto"
    assert verify_quoted_span(rc2.source_ref, rc2.source_span, {"jira:TEST-1#comment-1": issue.comments[0].body})


@pytest.mark.asyncio
async def test_any_ticket_or_mr_combo_open_and_standalone() -> None:
    issues = [
        IssueRecord(
            key="ESC-509",
            summary="Escrow shortage notice calculation slow on batch run",
            description="Batch escrow shortage calculation times out on large portfolios.",
            status="In Progress",
            app_hint="escrow",
        ),
    ]
    mrs = [
        MergeRequestRecord(
            id="MR-901",
            title="Optimize escrow annual analysis batch query",
            description="Standalone performance refactor with no Jira key.",
            state="opened",
            web_url="https://gitlab.example/mr/901",
            changed_files=("src/escrow/Services/AnnualAnalysisCalculator.cs",),
        ),
    ]
    issue_tracker = MockIssueTrackerProvider(issues)
    scm = MockScmProvider(mrs)
    graph_store = FakeGraphStore()

    counts = await ingest_past_experience(
        issue_tracker,
        scm,
        graph_store,
        include_open=True,
        include_unlinked_mrs=True,
    )
    assert counts["issues"] == 1
    assert counts["merge_requests"] == 1

    # Resolved-only filter abstains on open ticket + open standalone MR
    resolved_only = await find_similar_issues(
        "Escrow annual analysis batch calculation slow",
        graph_store=graph_store,
        include_open=False,
    )
    assert resolved_only.abstained is True

    # Default include_open=True + include_standalone_mrs=True surfaces open ticket + standalone MR
    any_combo = await find_similar_issues(
        "Escrow annual analysis batch calculation slow",
        graph_store=graph_store,
        include_open=True,
        include_standalone_mrs=True,
    )
    assert any_combo.abstained is False
    keys = {m.issue_key: m for m in any_combo.results}
    assert "ESC-509" in keys
    assert keys["ESC-509"].status == "In Progress"
    assert keys["ESC-509"].entry_type == "issue"
    assert "MR-901" in keys
    assert keys["MR-901"].status == "opened"
    assert keys["MR-901"].entry_type == "merge_request"
    assert "gitlab:MR-901" in keys["MR-901"].citations
    assert "eakg:escrow/annual-analysis" in keys["MR-901"].citations


_SSCSP_CAPS: tuple[CapabilityRef, ...] = (
    CapabilityRef(
        iri=f"{EAKG_CAP_NS}sscsp/primary-contact",
        label="sscsp/primary-contact",
        app="sscsp",
        keywords=(
            "primary",
            "contact",
            "business",
            "owner",
            "pmo",
            "organizationcontact",
            "servicer",
            "subservicer",
        ),
    ),
    CapabilityRef(
        iri=f"{EAKG_CAP_NS}sscsp/client-setup",
        label="sscsp/client-setup",
        app="sscsp",
        keywords=("sscsp", "subservicing", "client", "setup", "segment", "portal"),
    ),
)


def test_match_files_to_capabilities_non_app_hint_matches_keywords() -> None:
    """A feature hint that is not an app name still links to capabilities by keyword."""
    matched = match_files_to_capabilities(
        ("src/PrimaryContact/BusinessOwnerEditor.cs",),
        "PrimaryContact",
        _SSCSP_CAPS,
    )
    labels = {c.label for c in matched}
    assert "sscsp/primary-contact" in labels

    # A real app hint still filters out other apps.
    caps = _SSCSP_CAPS + (
        CapabilityRef(
            iri=f"{EAKG_CAP_NS}escrow/annual-analysis",
            label="escrow/annual-analysis",
            app="escrow",
            keywords=("escrow", "annual", "analysis"),
        ),
    )
    filtered = match_files_to_capabilities(
        ("src/PrimaryContact/BusinessOwnerEditor.cs",),
        "escrow",
        caps,
    )
    assert [c.label for c in filtered] == ["escrow/annual-analysis"]


@pytest.mark.asyncio
async def test_near_exact_summary_ranks_above_cap_only_match() -> None:
    """A long description must not hide an exact summary match (SEF-12073 case)."""
    from packages.common.providers.graph_store import named_graph_iri
    from packages.eakg.past_experience import PAST_GRAPH_NAME, PAST_NS

    store = FakeGraphStore()
    cap_iri = f"{EAKG_CAP_NS}sscsp/primary-contact"
    long_description = " ".join(
        ["detailed steps", "reproduced in staging", "checked logs", "trace ids"] * 15
    )
    turtle = f"""
@prefix past: <{PAST_NS}> .
<https://loanops.local/ontology/past#issue/sef-12073> a past:Issue ;
  past:issueKey "SEF-12073" ;
  past:summary "SSCSP can't save Business Owner or PMO Contact" ;
  past:description "{long_description}" ;
  past:status "Done" ;
  past:resolvedAt "2026-09-01T00:00:00Z" .

<https://loanops.local/ontology/past#issue/sef-11951> a past:Issue ;
  past:issueKey "SEF-11951" ;
  past:summary "Subservicer portal contact list slow to load" ;
  past:description "Portal page lists contacts and takes several seconds to render" ;
  past:status "Done" ;
  past:resolvedAt "2026-11-01T00:00:00Z" ;
  past:affects <{cap_iri}> ;
  past:capabilityLabel "sscsp/primary-contact" .
"""
    await store.replace_named_graph(named_graph_iri(PAST_GRAPH_NAME), turtle)

    res = await find_similar_issues(
        "SSCSP can't save Business Owner or PMO Contact",
        graph_store=store,
        capabilities=_SSCSP_CAPS,
    )
    assert res.abstained is False
    keys = [m.issue_key for m in res.results]
    assert keys[0] == "SEF-12073"
    assert "SEF-11951" in keys
