"""Generalized evidence helpers."""

from __future__ import annotations

from packages.eakg.semantic.state import (
    coerce_evidence,
    distinct_source_count,
    evidence_source_key,
)


def test_coerce_legacy_page_evidence() -> None:
    raw = {"page_id": "1", "section_key": "1#a", "quote": "escrow", "quote_hash": "abc"}
    out = coerce_evidence(raw)
    assert out["source_type"] == "sop_page"
    assert out["source_id"] == "1"
    assert out["locator"]["section_key"] == "1#a"
    assert out["stale"] is False


def test_distinct_sources_mixed() -> None:
    ev = [
        coerce_evidence({"page_id": "1", "quote": "a"}),
        {
            "source_type": "roslyn_symbol",
            "source_id": "Acme.Escrow",
            "quote": "Escrow",
            "quote_hash": "x",
        },
        coerce_evidence({"page_id": "1", "quote": "b"}),  # same sop source
    ]
    assert distinct_source_count(ev) == 2
    assert evidence_source_key(ev[1]) == "roslyn_symbol:Acme.Escrow"
