"""Shared Hypothesis settings profile for Knowledge Ingestion Studio property tests."""

from __future__ import annotations

from hypothesis import settings

INGEST_HYPOTHESIS_PROFILE = "ingest"
INGEST_HYPOTHESIS_SEED = 20261211


def configure_ingest_hypothesis() -> None:
    """Register and load the deterministic Hypothesis profile for ingest property tests."""
    settings.register_profile(
        INGEST_HYPOTHESIS_PROFILE,
        deadline=None,
        max_examples=200,
        derandomize=True,
    )
    settings.load_profile(INGEST_HYPOTHESIS_PROFILE)
