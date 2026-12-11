"""Property 1: Diff buckets partition attributable review items with exact family sub-totals."""

from __future__ import annotations

from hypothesis import given, seed
from hypothesis import strategies as st
from packages.eakg.ingest.diff import DIFF_BUCKETS, compute_diff_from_items
from packages.eakg.tests.hypothesis_profile import (
    INGEST_HYPOTHESIS_SEED,
    configure_ingest_hypothesis,
)

configure_ingest_hypothesis()

_FAMILIES = ("engineering", "capability", "relationship", "process", "past_experience", "semantic")
_ITEM_TYPES = ("entity", "relationship")


@st.composite
def _review_items(draw: st.DrawFn) -> list[dict[str, object]]:
    n = draw(st.integers(min_value=0, max_value=25))
    items: list[dict[str, object]] = []
    for i in range(n):
        items.append(
            {
                "item_id": f"item_{i}",
                "item_type": draw(st.sampled_from(_ITEM_TYPES)),
                "family": draw(st.sampled_from(_FAMILIES)),
                "newly_introduced": draw(st.booleans()),
                "hash_changed": draw(st.booleans()),
                "duplicate_suppressed": draw(st.booleans()),
                "has_reject_decision": draw(st.booleans()),
                "evidence_refs": [f"ref:{i}"],
            }
        )
    return items


@seed(INGEST_HYPOTHESIS_SEED)
@given(items=_review_items())
def test_property_1_diff_buckets_partition_and_subtotals(items: list[dict[str, object]]) -> None:
    """Property 1: buckets partition multiset cleanly and per-family sub-totals match row counts."""
    diff = compute_diff_from_items(items)
    buckets = diff["buckets"]

    # Mutually exclusive and exhaustive union equals input multiset
    assigned_ids = [row["item_id"] for b in DIFF_BUCKETS for row in buckets[b]]
    assert len(assigned_ids) == len(items)
    assert sorted(assigned_ids) == sorted(str(it["item_id"]) for it in items)

    bucket_id_sets = [{row["item_id"] for row in buckets[b]} for b in DIFF_BUCKETS]
    for i in range(len(DIFF_BUCKETS)):
        for j in range(i + 1, len(DIFF_BUCKETS)):
            assert bucket_id_sets[i].isdisjoint(bucket_id_sets[j])

    # Per-family sub-totals match per-family bucket row counts
    for fam, sub in diff["by_family"].items():
        fam_in_buckets = {
            b: [r for r in buckets[b] if r["family"] == fam]
            for b in DIFF_BUCKETS
        }
        for b in DIFF_BUCKETS:
            assert sub[b] == len(fam_in_buckets[b])
            assert sub["entities_by_bucket"][b] == sum(
                1 for r in fam_in_buckets[b] if r["item_type"] == "entity"
            )
            assert sub["relationships_by_bucket"][b] == sum(
                1 for r in fam_in_buckets[b] if r["item_type"] == "relationship"
            )
        assert sub["total"] == sum(sub[b] for b in DIFF_BUCKETS)
        assert sub["total"] == sub["entities"] + sub["relationships"]

    totals = diff["totals"]
    assert totals["total"] == len(items)
    assert totals["entities"] + totals["relationships"] == len(items)
    for b in DIFF_BUCKETS:
        assert totals[b] == len(buckets[b])
