"""Property 2: Executable flag equivalence over independent gate results."""

from __future__ import annotations

from hypothesis import given, seed
from hypothesis import strategies as st
from packages.eakg.ingest.validate import derive_executable
from packages.eakg.tests.hypothesis_profile import (
    INGEST_HYPOTHESIS_SEED,
    configure_ingest_hypothesis,
)

configure_ingest_hypothesis()


@seed(INGEST_HYPOTHESIS_SEED)
@given(
    source_flags=st.lists(st.booleans(), min_size=1, max_size=6),
    pair_flags=st.lists(st.booleans(), min_size=1, max_size=8),
    layer_flags=st.lists(st.booleans(), min_size=0, max_size=5),
    busy_pipelines=st.lists(st.text(min_size=1, max_size=12), min_size=0, max_size=4),
)
def test_property_2_executable_flag_equivalence(
    source_flags: list[bool],
    pair_flags: list[bool],
    layer_flags: list[bool],
    busy_pipelines: list[str],
) -> None:
    """Property 2: executable is true iff no source, pair, layer, or busy gate is violated."""
    sources = [
        {
            "source_id": f"src_{i}",
            "ok": ok,
            "problem": None if ok else f"invalid src_{i}",
        }
        for i, ok in enumerate(source_flags)
    ]
    pairs = [
        {
            "pipeline_id": f"p_{i}",
            "source_id": f"src_{i % len(sources)}",
            "ok": ok,
            "reason": None if ok else f"incompatible p_{i}",
        }
        for i, ok in enumerate(pair_flags)
    ]
    layers = [
        {
            "pipeline_id": f"p_{i}",
            "layer": "vocabulary",
            "ok": ok,
            "reason": None if ok else "unmet layer",
        }
        for i, ok in enumerate(layer_flags)
    ]
    busy = [
        {"pipeline_id": pid, "active_run_id": f"run_{i}"}
        for i, pid in enumerate(busy_pipelines)
    ]

    expected = (
        all(source_flags)
        and all(pair_flags)
        and all(layer_flags)
        and len(busy) == 0
    )
    assert (
        derive_executable(sources=sources, pairs=pairs, layers=layers, busy=busy)
        is expected
    )
