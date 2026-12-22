"""Comprehensive tests for Jira–GitLab Link Discovery (ADR-041)."""

from __future__ import annotations

import pytest

from packages.common.providers.graph_store import named_graph_iri
from packages.common.providers.issue_tracker import (
    IssueComment,
    IssueRecord,
    IssueRemoteLink,
)
from packages.common.providers.scm import MergeRequestRecord
from packages.common.providers.testing import (
    FakeGraphStore,
    MockIssueTrackerProvider,
    MockScmProvider,
)
from packages.eakg.link_discovery import (
    PAST_LINKS_GRAPH_NAME,
    LinkCandidate,
    LinkDiscoveryService,
    LinkEvidence,
    create_manual_link,
    decide_link,
    dedupe_candidates,
    list_links,
    make_link_id,
    mr_composite_id,
    score_candidate,
    scrub_evidence_excerpt,
    upsert_links,
)
from packages.eakg.past_experience import (
    PAST_GRAPH_NAME,
    PAST_NS,
    find_similar_issues,
    ingest_past_experience,
)


def test_source_class_independence_and_thresholds() -> None:
    """MR title + description share source_class='mr_text' -> single class stays candidate."""
    single_class = LinkCandidate(
        issue_key="ESC-101",
        project_id="10",
        mr_iid="401",
        discovery_methods=("mr_text",),
        evidence=(
            LinkEvidence("mr_text", "mr_text", "gitlab:10!401#title", "h1", "ESC-101 fix"),
            LinkEvidence("mr_text", "mr_text", "gitlab:10!401#description", "h2", "Fixes ESC-101"),
        ),
    )
    scored_single = score_candidate(single_class)
    assert scored_single.verification_status == "candidate"
    assert scored_single.distinct_source_classes == ("mr_text",)

    # Two distinct source classes -> auto_confirmed
    two_classes = LinkCandidate(
        issue_key="ESC-101",
        project_id="10",
        mr_iid="401",
        discovery_methods=("mr_text", "branch"),
        evidence=(
            LinkEvidence("mr_text", "mr_text", "gitlab:10!401#text", "h1", "ESC-101 fix"),
            LinkEvidence("branch", "branch", "gitlab:10!401#branch", "h2", "fix/ESC-101"),
        ),
    )
    scored_two = score_candidate(two_classes)
    assert scored_two.verification_status == "auto_confirmed"
    assert scored_two.confidence > scored_single.confidence

    # Priority 1-2 auto-confirm directly after parse
    remote_only = LinkCandidate(
        issue_key="ESC-101",
        project_id="10",
        mr_iid="401",
        discovery_methods=("remote_link",),
        evidence=(
            LinkEvidence("jira_side", "remote_link", "jira:ESC-101#remotelink:1", "h3", "url"),
        ),
    )
    assert score_candidate(remote_only).verification_status == "auto_confirmed"

    explicit_url = LinkCandidate(
        issue_key="ESC-101",
        project_id="10",
        mr_iid="401",
        discovery_methods=("explicit_url",),
        evidence=(
            LinkEvidence("jira_side", "explicit_url", "jira:ESC-101#description", "h4", "url"),
        ),
    )
    assert score_candidate(explicit_url).verification_status == "auto_confirmed"


def test_dedupe_and_composite_mr_key_no_collision() -> None:
    """Same MR iid across different GitLab projects stays distinct."""
    c1 = LinkCandidate(
        issue_key="ESC-1",
        project_id="10",
        mr_iid="42",
        discovery_methods=("mr_text",),
        evidence=(LinkEvidence("mr_text", "mr_text", "r1", "h1", "a"),),
    )
    c2 = LinkCandidate(
        issue_key="esc-1",
        project_id="10",
        mr_iid="42",
        discovery_methods=("branch",),
        evidence=(LinkEvidence("branch", "branch", "r2", "h2", "b"),),
    )
    c3 = LinkCandidate(
        issue_key="ESC-1",
        project_id="20",
        mr_iid="42",
        discovery_methods=("mr_text",),
        evidence=(LinkEvidence("mr_text", "mr_text", "r3", "h3", "c"),),
    )
    merged = dedupe_candidates([c1, c2, c3])
    assert len(merged) == 2
    by_mr = {m.mr_id: m for m in merged}
    assert set(by_mr) == {mr_composite_id("10", "42"), mr_composite_id("20", "42")}
    assert set(by_mr["10!42"].discovery_methods) == {"mr_text", "branch"}
    assert len(by_mr["10!42"].evidence) == 2


@pytest.mark.asyncio
async def test_scrub_strips_identity_trailers_and_calls_anonymise() -> None:
    from types import SimpleNamespace

    msg = (
        "ESC-101: fix rounding for alice@example.com\n\n"
        "Co-authored-by: Jane Doe <jane@example.com>\n"
        "Signed-off-by: John Smith <john@example.com>"
    )
    called_with: list[str] = []

    class _FakePii:
        async def anonymise(self, text: str) -> SimpleNamespace:
            called_with.append(text)
            return SimpleNamespace(
                anonymised=text.replace("alice@example.com", "<EMAIL_ADDRESS>")
            )

    digest, excerpt = await scrub_evidence_excerpt(msg, _FakePii())
    assert len(digest) == 16
    assert len(called_with) == 1
    assert "Jane Doe" not in excerpt
    assert "John Smith" not in excerpt
    assert "alice@example.com" not in excerpt
    assert "<EMAIL_ADDRESS>" in excerpt
    assert "ESC-101: fix rounding" in excerpt


def test_empty_project_id_and_gitlab_meta_scoring_hardening() -> None:
    """Prio 1-2 with empty project_id stays candidate; mr_text+gitlab_meta alone stays candidate."""
    no_pid = LinkCandidate(
        issue_key="ESC-101",
        project_id="",
        mr_iid="401",
        discovery_methods=("remote_link",),
        evidence=(
            LinkEvidence("jira_side", "remote_link", "jira:ESC-101#remotelink:1", "h1", "url"),
        ),
    )
    assert score_candidate(no_pid).verification_status == "candidate"

    mr_text_plus_meta = LinkCandidate(
        issue_key="ESC-101",
        project_id="10",
        mr_iid="401",
        discovery_methods=("mr_text", "gitlab_related"),
        evidence=(
            LinkEvidence("mr_text", "mr_text", "gitlab:10!401#text", "h1", "ESC-101"),
            LinkEvidence("gitlab_meta", "gitlab_related", "gitlab:10!401#related", "h2", "ESC-101"),
        ),
    )
    assert score_candidate(mr_text_plus_meta).verification_status == "candidate"


@pytest.mark.asyncio
async def test_manual_confirm_without_mr_in_past_experience_is_visible() -> None:
    """Regression for Blocker 1: confirmed link in links graph shows in find_similar_issues
    even when past-experience graph has no MR node for it."""
    gs = FakeGraphStore()
    past_iri = named_graph_iri(PAST_GRAPH_NAME)
    turtle = f"""
@prefix past: <{PAST_NS}> .
<https://loanops.local/ontology/past#issue/ESC-321> a past:Issue ;
  past:issueKey "ESC-321" ;
  past:summary "Escrow shortage rounding mismatch" ;
  past:description "Shortage calculation off by one cent" ;
  past:status "Resolved" ;
  past:resolvedAt "2026-11-01T00:00:00Z" .
"""
    await gs.replace_named_graph(past_iri, turtle)
    await create_manual_link(
        gs,
        issue_key="ESC-321",
        project_id="10",
        mr_iid="321",
        reviewer="alice",
        mr_title="Fix escrow shortage rounding",
    )

    res = await find_similar_issues("Escrow shortage rounding mismatch", graph_store=gs)
    assert res.abstained is False
    esc = next(m for m in res.results if m.issue_key == "ESC-321")
    assert esc.mr_status == "linked"
    assert len(esc.merge_requests) == 1
    assert esc.merge_requests[0]["id"] == "10!321"
    assert esc.merge_requests[0]["title"] == "Fix escrow shortage rounding"


@pytest.mark.asyncio
async def test_many_to_many_and_project_mapping_cost_control() -> None:
    """One issue -> many MRs; one MR -> many issues; unmapped projects skip branch/commit."""
    issues = [
        IssueRecord(
            key="ESC-10",
            summary="Escrow issue A",
            description="See https://gitlab.local/escrow/merge_requests/1",
            status="Resolved",
            remote_links=(
                IssueRemoteLink(
                    id="rl-1",
                    url="https://gitlab.local/escrow/merge_requests/2",
                    title="Second MR",
                ),
            ),
        ),
        IssueRecord(
            key="FEE-20",
            summary="Fee issue B",
            description="Linked only by branch",
            status="Resolved",
        ),
    ]
    mrs = [
        MergeRequestRecord(
            id="10!1",
            project_id="10",
            iid="1",
            source_branch="fix/ESC-10-and-FEE-20",
            title="ESC-10: Shared fix",
            description="Also touches FEE-20",
            state="merged",
            web_url="https://gitlab.local/escrow/merge_requests/1",
            commit_messages=("ESC-10: shared commit",),
            related_issue_keys=("ESC-10", "FEE-20"),
        ),
        MergeRequestRecord(
            id="10!2",
            project_id="10",
            iid="2",
            source_branch="fix/ESC-10-followup",
            title="ESC-10: Followup",
            description="",
            state="merged",
            web_url="https://gitlab.local/escrow/merge_requests/2",
        ),
        MergeRequestRecord(
            id="99!3",
            project_id="99",
            iid="3",
            source_branch="fix/FEE-20-only-branch",
            title="Unrelated title",
            description="No key in text",
            state="merged",
            web_url="https://gitlab.local/other/merge_requests/3",
            commit_messages=("FEE-20: branch/commit only",),
        ),
    ]
    tracker = MockIssueTrackerProvider(issues)
    scm = MockScmProvider(mrs)
    gs = FakeGraphStore()

    # Without mapping: FEE-20 must NOT discover 99!3 via branch/commit
    lds_no_map = LinkDiscoveryService(tracker, scm, graph_store=gs)
    esc_links = await lds_no_map.discover_links_for_issue("ESC-10")
    assert {l.mr_id for l in esc_links} == {"10!1", "10!2"}

    fee_no_map = await lds_no_map.discover_links_for_issue("FEE-20")
    assert all(l.mr_id != "99!3" for l in fee_no_map)

    # With mapping: FEE-20 discovers 99!3 via branch AND commit -> auto_confirmed
    lds_mapped = LinkDiscoveryService(
        tracker,
        scm,
        graph_store=gs,
        jira_project_to_gitlab={"FEE": ["99"]},
    )
    fee_mapped = await lds_mapped.discover_links_for_issue("FEE-20")
    mr3 = next(l for l in fee_mapped if l.mr_id == "99!3")
    assert mr3.verification_status == "auto_confirmed"
    assert set(mr3.distinct_source_classes) == {"branch", "commit"}

    # Reverse direction: MR 10!1 discovers both ESC-10 and FEE-20
    mr1_links = await lds_mapped.discover_links_for_mr("10", "1")
    assert {l.issue_key for l in mr1_links} == {"ESC-10", "FEE-20"}


@pytest.mark.asyncio
async def test_two_graph_write_model_and_sticky_human_decisions() -> None:
    """past-experience graph has zero fixedBy; re-ingest never overwrites rejected/human_confirmed."""
    issue = IssueRecord(
        key="ESC-77",
        summary="Escrow shortage calculation drift",
        description="Escrow shortage drifts on monthly analysis",
        status="Resolved",
        app_hint="escrow",
        resolved_at="2026-10-01T00:00:00Z",
        comments=(
            IssueComment(
                id="c1",
                author_role="eng-1",
                body="See https://gitlab.local/escrow/merge_requests/77",
                created_at="2026-10-01T00:00:00Z",
            ),
        ),
    )
    mr = MergeRequestRecord(
        id="10!77",
        project_id="10",
        iid="77",
        source_branch="fix/ESC-77",
        title="ESC-77: Fix shortage drift",
        description="Resolves ESC-77",
        state="merged",
        web_url="https://gitlab.local/escrow/merge_requests/77",
        changed_files=("src/escrow/Controllers/ConfigController.cs",),
        related_issue_keys=("ESC-77",),
    )
    tracker = MockIssueTrackerProvider([issue])
    scm = MockScmProvider([mr])
    gs = FakeGraphStore()

    await ingest_past_experience(
        tracker,
        scm,
        gs,
        jira_project_to_gitlab={"ESC": ["10"]},
    )

    # Assert past-experience graph contains ZERO past:fixedBy triples
    past_iri = named_graph_iri(PAST_GRAPH_NAME)
    q_past = await gs.query(
        f"PREFIX past: <{PAST_NS}> "
        f"SELECT ?s ?o WHERE {{ GRAPH <{past_iri}> {{ ?s past:fixedBy ?o . }} }}"
    )
    assert q_past.get("results", {}).get("bindings", []) == []

    # Assert past-experience-links graph DOES hold confirmed past:fixedBy
    links_iri = named_graph_iri(PAST_LINKS_GRAPH_NAME)
    q_links = await gs.query(
        f"PREFIX past: <{PAST_NS}> "
        f"SELECT ?s ?o WHERE {{ GRAPH <{links_iri}> {{ ?s past:fixedBy ?o . }} }}"
    )
    assert len(q_links.get("results", {}).get("bindings", [])) == 1

    # Human rejects the link -> sticky!
    lid = make_link_id("ESC-77", "10", "77")
    rejected = await decide_link(gs, lid, "reject", reviewer="alice", note="wrong MR")
    assert rejected.verification_status == "rejected"

    # Re-ingest must NOT overwrite rejected decision or restore past:fixedBy
    await ingest_past_experience(
        tracker,
        scm,
        gs,
        jira_project_to_gitlab={"ESC": ["10"]},
    )
    stored = await list_links(gs, issue_key="ESC-77")
    assert stored[0].verification_status == "rejected"
    assert stored[0].reviewer == "alice"

    q_links_after = await gs.query(
        f"PREFIX past: <{PAST_NS}> "
        f"SELECT ?s ?o WHERE {{ GRAPH <{links_iri}> {{ ?s past:fixedBy ?o . }} }}"
    )
    assert q_links_after.get("results", {}).get("bindings", []) == []

    # find_similar_issues must NOT report the rejected MR
    res = await find_similar_issues(
        "Escrow shortage calculation drift",
        graph_store=gs,
    )
    assert res.abstained is False
    esc77 = next(m for m in res.results if m.issue_key == "ESC-77")
    assert esc77.merge_requests == ()
    assert esc77.mr_status == "no_linked_mr"


@pytest.mark.asyncio
async def test_webhook_unknown_issue_creates_candidate_only_and_is_idempotent() -> None:
    """Webhook for unknown Jira key creates candidate link only — no stub past:Issue node."""
    tracker = MockIssueTrackerProvider([])
    scm = MockScmProvider([])
    gs = FakeGraphStore()
    lds = LinkDiscoveryService(tracker, scm, graph_store=gs)

    payload = {
        "object_kind": "merge_request",
        "project": {"id": 42},
        "object_attributes": {
            "iid": 99,
            "target_project_id": 42,
            "title": "SEF-9999: Fix webhook timeout",
            "description": "Single source class text only",
            "source_branch": "refactor/cleanup",
            "updated_at": "2026-12-22T01:00:00Z",
        },
    }
    first = await lds.ingest_webhook_event(payload, persist=True)
    second = await lds.ingest_webhook_event(payload, persist=True)
    assert len(first) == 1
    assert len(second) == 1
    assert first[0].verification_status == "candidate"

    stored = await list_links(gs)
    assert len(stored) == 1
    assert stored[0].issue_key == "SEF-9999"
    assert stored[0].mr_id == "42!99"

    # No stub past:Issue created in past-experience
    past_iri = named_graph_iri(PAST_GRAPH_NAME)
    q_issues = await gs.query(
        f"PREFIX past: <{PAST_NS}> "
        f"SELECT ?s WHERE {{ GRAPH <{past_iri}> {{ ?s a past:Issue . }} }}"
    )
    assert q_issues.get("results", {}).get("bindings", []) == []

    # Candidate must NOT emit past:fixedBy
    links_iri = named_graph_iri(PAST_LINKS_GRAPH_NAME)
    q_fixed = await gs.query(
        f"PREFIX past: <{PAST_NS}> "
        f"SELECT ?s ?o WHERE {{ GRAPH <{links_iri}> {{ ?s past:fixedBy ?o . }} }}"
    )
    assert q_fixed.get("results", {}).get("bindings", []) == []


@pytest.mark.asyncio
async def test_candidate_only_link_does_not_feed_find_similar_issues() -> None:
    """Query gate: candidate links never appear in find_similar_issues."""
    issue = IssueRecord(
        key="ESC-88",
        summary="Escrow analysis timeout bug",
        description="Timeout during annual analysis",
        status="Resolved",
        app_hint="escrow",
        resolved_at="2026-11-01T00:00:00Z",
    )
    mr = MergeRequestRecord(
        id="10!88",
        project_id="10",
        iid="88",
        source_branch="chore/misc",
        title="ESC-88: Possible fix",
        description="Single source class only",
        state="merged",
        web_url="https://gitlab.local/escrow/merge_requests/88",
        changed_files=("src/escrow/Controllers/ConfigController.cs",),
    )
    tracker = MockIssueTrackerProvider([issue])
    scm = MockScmProvider([mr])
    gs = FakeGraphStore()

    await ingest_past_experience(tracker, scm, gs)
    links = await list_links(gs, issue_key="ESC-88")
    assert len(links) == 1
    assert links[0].verification_status == "candidate"

    res = await find_similar_issues("Escrow analysis timeout bug", graph_store=gs)
    assert res.abstained is False
    esc88 = next(m for m in res.results if m.issue_key == "ESC-88")
    assert esc88.merge_requests == ()
    assert esc88.mr_status == "no_linked_mr"
