"""Unit tests for deterministic advisory layer triage (ADR-037)."""

from __future__ import annotations

import pytest

from packages.vocab.models import CandidateEvidence, VocabCandidateRecord
from packages.vocab.triage import classify_candidate, classify_candidates


@pytest.mark.parametrize(
    ("label", "expected_layer", "expected_role"),
    [
        ("Effective Date", "metadata", "effective_date"),
        ("Approval Date", "metadata", "effective_date"),
        ("Approved By", "metadata", "owner"),
        ("**Authority:**", "metadata", "authority"),
        ("**Document Maintenance:**", "metadata", "document_maintenance"),
        ("**Analysis not allowed for...**", "noise", ""),
        ("Column H", "noise", ""),
        ("Create", "noise", ""),
        ("escrow analysis", "vocabulary", ""),
        ("Escrow Department", "vocabulary", ""),
        ("Analysis not allowed for Non-Impounded Loans", "process_rule", ""),
        ("Annual Tax decrease = $300", "process_rule", ""),
        ("60-month shortage spread", "vocabulary", ""),
        ("Fannie Mae and Freddie Mac", "vocabulary", ""),
    ],
)
def test_classify_candidate_rules(
    label: str,
    expected_layer: str,
    expected_role: str,
) -> None:
    hint = classify_candidate(label, [])
    assert hint.suggested_layer == expected_layer
    assert hint.metadata_role == expected_role
    assert hint.source == "rules"
    assert hint.triage_reason != ""


def test_classify_candidate_preamble_locator() -> None:
    ev = [
        CandidateEvidence(
            doc_id="doc1",
            segment_id="seg1",
            source_type="confluence_page",
            locator={"section_key": "_preamble"},
            start_char=0,
            end_char=10,
            quote="Some Header",
            quote_hash="abc",
            extractor_id="regex_rules",
            extractor_version="1.0",
            extracted_at="2026-11-30T00:00:00Z",
        )
    ]
    hint = classify_candidate("SOP Number", ev)
    assert hint.suggested_layer == "metadata"
    assert hint.metadata_role == "structural_header"


def test_classify_candidates_mutates_in_place() -> None:
    cand = VocabCandidateRecord(
        candidate_id="c1",
        signature="sig1",
        domain="escrow",
        label="Effective Date",
        pref_label="Effective Date",
        normalized_label="effective date",
    )
    assert cand.triage.suggested_layer == "vocabulary"
    classify_candidates([cand])
    assert cand.triage.suggested_layer == "metadata"
    assert cand.triage.metadata_role == "effective_date"


def test_classify_candidates_empty_list() -> None:
    classify_candidates([])
