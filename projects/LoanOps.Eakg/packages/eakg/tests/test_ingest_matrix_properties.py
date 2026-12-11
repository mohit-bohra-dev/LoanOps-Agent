"""Property 5: Compatibility matrix totality and parameter invariance."""

from __future__ import annotations

from hypothesis import given, seed
from hypothesis import strategies as st
from packages.eakg.ingest.sources import VALID_SOURCE_KINDS
from packages.eakg.ingest.validate import COMPATIBILITY_MATRIX, check_pair_compatibility
from packages.eakg.tests.hypothesis_profile import (
    INGEST_HYPOTHESIS_SEED,
    configure_ingest_hypothesis,
)

configure_ingest_hypothesis()

_CATALOGUED_PIPELINES = (
    *sorted(COMPATIBILITY_MATRIX.keys()),
    "openapi_to_api_index",
    "eakg_sync_nightly",
    "code_to_eakg",
    "crawl_confluence_spaces",
    "semantic_taxonomy",
    "semantic_thesaurus",
    "semantic_ontology",
    "sop_to_knowledge_graph",
)

_PARAM_VALS = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-10, 100),
    st.text(min_size=0, max_size=20),
    st.lists(st.text(min_size=1, max_size=8), max_size=3),
)


@seed(INGEST_HYPOTHESIS_SEED)
@given(
    kind=st.sampled_from(sorted(VALID_SOURCE_KINDS)),
    pipeline_id=st.sampled_from(_CATALOGUED_PIPELINES),
    params=st.dictionaries(st.text(min_size=1, max_size=12), _PARAM_VALS, max_size=5),
)
def test_property_5_compatibility_matrix_totality(
    kind: str,
    pipeline_id: str,
    params: dict[str, object],
) -> None:
    """Property 5: total verdict per (kind, pipeline_id), invariant to parameter overrides."""
    base = check_pair_compatibility(kind, pipeline_id)
    with_params = check_pair_compatibility(kind, pipeline_id, params=params)

    assert set(base.keys()) == {"pipeline_id", "kind", "ok", "reason"}
    assert isinstance(base["ok"], bool)
    if base["ok"]:
        assert base["reason"] is None
        assert kind in COMPATIBILITY_MATRIX.get(pipeline_id, ())
    else:
        assert isinstance(base["reason"], str) and len(base["reason"]) > 0
        assert kind not in COMPATIBILITY_MATRIX.get(pipeline_id, ())

    assert with_params == base
