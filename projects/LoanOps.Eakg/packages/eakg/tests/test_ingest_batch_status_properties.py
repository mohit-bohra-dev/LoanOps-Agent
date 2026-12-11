"""Property 4: Batch terminal status derivation from linked run statuses."""

from __future__ import annotations

from hypothesis import given, seed
from hypothesis import strategies as st
from packages.eakg.ingest.batches import derive_batch_status
from packages.eakg.tests.hypothesis_profile import (
    INGEST_HYPOTHESIS_SEED,
    configure_ingest_hypothesis,
)

configure_ingest_hypothesis()

_TERMINAL = ("succeeded", "partial", "failed")
_ALL_STATUSES = ("queued", "running", "succeeded", "partial", "failed")


@seed(INGEST_HYPOTHESIS_SEED)
@given(statuses=st.lists(st.sampled_from(_TERMINAL), min_size=1, max_size=10))
def test_property_4_terminal_status_derivation(statuses: list[str]) -> None:
    """Property 4: all succeeded -> succeeded; all failed -> failed; mixed/partial -> partial."""
    derived = derive_batch_status(statuses)
    if all(s == "succeeded" for s in statuses):
        assert derived == "succeeded"
    elif all(s == "failed" for s in statuses):
        assert derived == "failed"
    else:
        assert derived == "partial"


@seed(INGEST_HYPOTHESIS_SEED)
@given(
    prefix=st.lists(st.sampled_from(_ALL_STATUSES), max_size=5),
    active=st.sampled_from(("queued", "running")),
    suffix=st.lists(st.sampled_from(_ALL_STATUSES), max_size=5),
)
def test_property_4_non_terminal_never_produces_terminal_status(
    prefix: list[str],
    active: str,
    suffix: list[str],
) -> None:
    """Non-terminal multisets never produce a terminal batch status."""
    assert derive_batch_status([*prefix, active, *suffix]) is None
