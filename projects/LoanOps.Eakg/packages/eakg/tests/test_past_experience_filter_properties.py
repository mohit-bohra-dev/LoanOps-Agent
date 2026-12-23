"""Property 3: Past-experience issue filtering set equality."""

from __future__ import annotations

import asyncio
from pathlib import Path

from hypothesis import given, seed
from hypothesis import strategies as st
from packages.common.providers.graph_store import named_graph_iri
from packages.common.providers.issue_tracker import FixtureIssueTrackerProvider
from packages.common.providers.scm import FixtureScmProvider
from packages.common.providers.testing import FakeGraphStore
from packages.eakg.past_experience import PAST_GRAPH_NAME, PAST_NS, ingest_past_experience
from packages.eakg.tests.hypothesis_profile import (
    INGEST_HYPOTHESIS_SEED,
    configure_ingest_hypothesis,
)

configure_ingest_hypothesis()

_ROOT = Path(__file__).resolve().parents[5]
_KNOWN_RESOLVED_KEYS = (
    "ESC-101",
    "ESC-102",
    "ESC-103",
    "FEE-201",
    "FEE-202",
    "FEE-203",
)
_UNKNOWN_KEYS = ("UNKNOWN-1", "MISSING-99", "NOPE-404")


async def _ingested_issue_keys(gs: FakeGraphStore) -> set[str]:
    graph_iri = named_graph_iri(PAST_GRAPH_NAME)
    res = await gs.query(
        f"PREFIX past: <{PAST_NS}> "
        f"SELECT ?k WHERE {{ GRAPH <{graph_iri}> {{ ?s a past:Issue ; past:issueKey ?k . }} }}"
    )
    return {
        str(row["k"]["value"])
        for row in res.get("results", {}).get("bindings", [])
        if isinstance(row.get("k"), dict) and row["k"].get("value")
    }


@seed(INGEST_HYPOTHESIS_SEED)
@given(
    known_subset=st.lists(st.sampled_from(_KNOWN_RESOLVED_KEYS), unique=True),
    unknown_subset=st.lists(st.sampled_from(_UNKNOWN_KEYS), unique=True),
)
def test_property_3_issue_keys_filtering_set_equality(
    known_subset: list[str],
    unknown_subset: list[str],
) -> None:
    """Property 3: issue_keys=S ingests exactly S ∩ resolvable; unknown keys never fail or appear."""
    issue_tracker = FixtureIssueTrackerProvider(_ROOT / "data/fixtures/jira")
    scm = FixtureScmProvider(_ROOT / "data/fixtures/gitlab")
    gs = FakeGraphStore()

    requested = [*known_subset, *unknown_subset]
    counts = asyncio.run(
        ingest_past_experience(
            issue_tracker, scm, gs, issue_keys=requested, include_open=False
        )
    )
    ingested = asyncio.run(_ingested_issue_keys(gs))

    expected = set(known_subset)
    assert ingested == expected
    assert counts["issues"] == len(expected)
    assert not (ingested & set(_UNKNOWN_KEYS))


def test_past_experience_absent_issue_keys_ingests_all_resolvable() -> None:
    issue_tracker = FixtureIssueTrackerProvider(_ROOT / "data/fixtures/jira")
    scm = FixtureScmProvider(_ROOT / "data/fixtures/gitlab")
    gs = FakeGraphStore()

    counts = asyncio.run(
        ingest_past_experience(issue_tracker, scm, gs, include_open=False)
    )
    ingested = asyncio.run(_ingested_issue_keys(gs))
    assert ingested == set(_KNOWN_RESOLVED_KEYS)
    assert counts["issues"] == len(_KNOWN_RESOLVED_KEYS)
