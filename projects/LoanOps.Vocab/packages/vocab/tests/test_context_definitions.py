"""Tests for ADR-038 Phase 1: contextual definitions, context resolver, fold, and integrity."""

from __future__ import annotations

import json
from dataclasses import dataclass

import pytest

from packages.eakg.proposal_integrity import (
    ProposalIntegrityError,
    assert_proposal_writable,
    audit_forbidden_proposal_statuses,
)
from packages.eakg.semantic.state import fold_candidates
from packages.vocab.bridge import candidate_to_semantic_proposal
from packages.vocab.config_schema import CommonRunConfig
from packages.vocab.models import (
    DocumentSegment,
    RawMention,
    VocabCandidateRecord,
)
from packages.vocab.processing.aggregator import aggregate_mentions
from packages.vocab.processing.context_resolver import resolve_mention_contexts
from packages.vocab.triage import classify_candidates


@dataclass
class _FakeReply:
    content: str


@dataclass
class _FakeChatProvider:
    reply: str

    async def complete(
        self,
        prompt: str,
        *,
        system: str = "",
        temperature: float = 0.0,
        max_tokens: int = 256,
        json_mode: bool = False,
    ) -> _FakeReply:
        return _FakeReply(content=self.reply)


def test_multi_definition_customer_preserves_both_contexts() -> None:
    segments = [
        DocumentSegment(
            doc_id="billing_sop_1",
            segment_id="s1",
            source_type="confluence_page",
            space_key="BILL",
            text="Customer means an account holder billed monthly for loan servicing fees.",
        ),
        DocumentSegment(
            doc_id="support_sop_1",
            segment_id="s2",
            source_type="confluence_page",
            space_key="SUPP",
            text="Customer means a borrower or authorized contact opening a support ticket.",
        ),
    ]
    mentions = [
        RawMention(
            surface_form="Customer",
            kind="concept",
            definition="An account holder billed monthly for loan servicing fees.",
            doc_id="billing_sop_1",
            segment_id="s1",
            source_type="confluence_page",
            quote="Customer means an account holder billed monthly for loan servicing fees.",
            extractor_id="regex_rules",
            extractor_version="1.0",
        ),
        RawMention(
            surface_form="Customer",
            kind="concept",
            definition="A borrower or authorized contact opening a support ticket.",
            doc_id="support_sop_1",
            segment_id="s2",
            source_type="confluence_page",
            quote="Customer means a borrower or authorized contact opening a support ticket.",
            extractor_id="regex_rules",
            extractor_version="1.0",
        ),
    ]

    counts = resolve_mention_contexts(mentions, segments, domain="servicing")
    assert counts["mapped"] == 2
    assert counts["unmapped"] == 0

    cands = aggregate_mentions(mentions, config=CommonRunConfig(domain="servicing"))
    assert len(cands) == 1
    cand = cands[0]
    assert len(cand.definitions) == 2
    depts = {d.context.department for d in cand.definitions}
    assert depts == {"Billing", "Support"}
    assert all(d.status == "unverified" for d in cand.definitions)
    assert all(d.quote_grounded is True for d in cand.definitions)
    assert all(d.extraction_method == "regex_rules" for d in cand.definitions)


def test_fold_round_trip_and_modify_definition_status() -> None:
    segments = [
        DocumentSegment(
            doc_id="billing_sop_1",
            segment_id="s1",
            source_type="confluence_page",
            space_key="BILL",
            text="Customer in billing.",
        ),
        DocumentSegment(
            doc_id="support_sop_1",
            segment_id="s2",
            source_type="confluence_page",
            space_key="SUPP",
            text="Customer in support.",
        ),
    ]
    mentions = [
        RawMention(
            surface_form="Customer",
            definition="Billed party on invoice.",
            doc_id="billing_sop_1",
            segment_id="s1",
            quote="Customer in billing.",
            extractor_id="regex_rules",
            extractor_version="1.0",
        ),
        RawMention(
            surface_form="Customer",
            definition="Ticket requester.",
            doc_id="support_sop_1",
            segment_id="s2",
            quote="Customer in support.",
            extractor_id="regex_rules",
            extractor_version="1.0",
        ),
    ]
    resolve_mention_contexts(mentions, segments, domain="servicing")
    cand = aggregate_mentions(mentions, config=CommonRunConfig(domain="servicing"))[0]
    prop = candidate_to_semantic_proposal(cand, domain="servicing")

    support_def_id = next(
        d["definition_id"] for d in prop["definitions"] if d["context"]["department"] == "Support"
    )
    decisions = [
        {
            "event": "ontology.decision",
            "domain": "servicing",
            "candidate_id": prop["candidate_id"],
            "action": "modify",
            "decided_at": "2026-11-30T12:00:00Z",
            "patch": {
                "definition_status": {"definition_id": support_def_id, "status": "approved"}
            },
        }
    ]
    states = fold_candidates([prop], decisions, domain="servicing", layer="vocabulary")
    st = states[prop["candidate_id"]]
    assert len(st.definitions) == 2
    assert st.definition == "Ticket requester."
    assert st.to_dict()["definitions"] == st.definitions


def test_legacy_records_without_definitions_still_load() -> None:
    legacy = VocabCandidateRecord.model_validate(
        {
            "candidate_id": "abc",
            "signature": "abc",
            "domain": "escrow",
            "label": "Escrow",
            "pref_label": "Escrow",
            "normalized_label": "escrow",
            "definition": "Funds held in trust.",
        }
    )
    assert legacy.definitions == []

    states = fold_candidates(
        [
            {
                "candidate_id": "abc",
                "signature": "abc",
                "domain": "escrow",
                "layer": "vocabulary",
                "kind": "concept",
                "label": "Escrow",
                "definition": "Funds held in trust.",
            }
        ],
        [],
        domain="escrow",
        layer="vocabulary",
    )
    assert states["abc"].definitions == []
    assert states["abc"].definition == "Funds held in trust."


def test_llm_inferred_context_stays_unverified(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeChatProvider(
        reply=json.dumps(
            {
                "department": "Treasury",
                "application": "wire-hub",
                "process": "wire-settlement",
                "note": "Inferred from excerpt",
            }
        )
    )
    monkeypatch.setattr(
        "packages.vocab.processing.context_resolver.get_chat_provider",
        lambda: fake,
    )
    segments = [
        DocumentSegment(
            doc_id="unmapped_doc_99",
            segment_id="s1",
            source_type="markdown_doc",
            text="Wire Settlement transfers funds via wire-hub for Treasury.",
        )
    ]
    mentions = [
        RawMention(
            surface_form="Wire Settlement",
            definition="Transfer of funds via wire-hub.",
            doc_id="unmapped_doc_99",
            segment_id="s1",
            quote="Wire Settlement transfers funds via wire-hub for Treasury.",
            extractor_id="regex_rules",
            extractor_version="1.0",
        )
    ]
    counts = resolve_mention_contexts(
        mentions, segments, domain="treasury", enable_llm_fallback=True
    )
    assert counts["llm_inferred"] == 1
    assert mentions[0].context_source == "llm_inferred"
    assert mentions[0].context is not None
    assert mentions[0].context.department == "Treasury"

    cand = aggregate_mentions(mentions, config=CommonRunConfig(domain="treasury"))[0]
    assert len(cand.definitions) == 1
    assert cand.definitions[0].context_source == "llm_inferred"
    assert cand.definitions[0].status == "unverified"


def test_ungrounded_llm_pass_definition_kept_as_unverified() -> None:
    mentions = [
        RawMention(
            surface_form="Escrow Cushion",
            definition="Reserve balance maintained in escrow account.",
            doc_id="escrow_sop",
            segment_id="s1",
            quote="Escrow Cushion",
            extractor_id="llm_pass",
            extractor_version="llm-pass-v1",
            features={"grounded": False},
        )
    ]
    cands = aggregate_mentions(mentions, config=CommonRunConfig(domain="escrow"))
    assert len(cands) == 1
    cdef = cands[0].definitions[0]
    assert cdef.extraction_method == "llm_pass"
    assert cdef.quote_grounded is False
    assert cdef.status == "unverified"


def test_integrity_guard_rejects_approved_definitions() -> None:
    bad_row = {
        "candidate_id": "c1",
        "domain": "escrow",
        "layer": "vocabulary",
        "status": "proposed",
        "definitions": [{"definition_id": "d1", "text": "Test", "status": "approved"}],
    }
    with pytest.raises(ProposalIntegrityError, match="definitions\\[\\]\\.status"):
        assert_proposal_writable(bad_row)

    findings = audit_forbidden_proposal_statuses([bad_row], repository_id="semantic:vocabulary:escrow")
    assert len(findings) == 1
    assert "approved" in findings[0]["status"]


def test_triage_unaffected_by_definitions() -> None:
    mentions = [
        RawMention(
            surface_form="Customer",
            definition="Billed account holder.",
            doc_id="billing_doc",
            segment_id="s1",
            quote="Customer",
            extractor_id="regex_rules",
            extractor_version="1.0",
        )
    ]
    cands = aggregate_mentions(mentions, config=CommonRunConfig(domain="billing"))
    classify_candidates(cands)
    assert cands[0].triage.suggested_layer == "vocabulary"
    assert len(cands[0].definitions) == 1
