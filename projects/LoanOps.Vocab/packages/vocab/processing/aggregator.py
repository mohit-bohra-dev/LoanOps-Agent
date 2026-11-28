"""Provenance-preserving aggregator across selected deterministic extractors."""

from __future__ import annotations

from datetime import UTC, datetime

from packages.eakg.semantic.state import quote_hash, signature
from packages.vocab.config_schema import CommonRunConfig
from packages.vocab.models import CandidateEvidence, RawMention, VocabCandidateRecord
from packages.vocab.processing.normalizer import normalize_term


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def aggregate_mentions(
    mentions: list[RawMention],
    *,
    config: CommonRunConfig,
) -> list[VocabCandidateRecord]:
    """Union raw mentions into deduplicated candidates preserving all provenance."""
    now = _utc_now()
    by_sig: dict[str, VocabCandidateRecord] = {}

    for m in mentions:
        surface = m.surface_form.strip()
        if not surface:
            continue
        norm, lemma = normalize_term(
            surface,
            split_identifiers=config.split_identifiers,
            lowercase=config.lowercase_normalize,
            strip_stopwords=config.strip_stopwords,
        )
        if not norm:
            continue
        sig = signature(config.domain, m.kind, norm, layer="vocabulary")
        ev = CandidateEvidence(
            doc_id=m.doc_id,
            segment_id=m.segment_id,
            source_type=m.source_type,
            source_id=m.doc_id,
            locator=m.locator,
            start_char=m.start_char,
            end_char=m.end_char,
            quote=m.quote,
            quote_hash=quote_hash(m.quote),
            extractor_id=m.extractor_id,
            extractor_version=m.extractor_version,
            extracted_at=now,
        )
        existing = by_sig.get(sig)
        if existing is None:
            by_sig[sig] = VocabCandidateRecord(
                candidate_id=sig,
                signature=sig,
                domain=config.domain,
                layer="vocabulary",
                kind=m.kind,
                label=surface,
                pref_label=surface,
                normalized_label=norm,
                lemma_form=lemma,
                source_forms=[surface],
                alt_labels=sorted({a.strip() for a in m.alt_labels if a.strip()}),
                definition=m.definition.strip(),
                extractors=[m.extractor_id],
                evidence=[ev],
                created_at=now,
                updated_at=now,
            )
        else:
            if surface not in existing.source_forms:
                existing.source_forms.append(surface)
            for alt in m.alt_labels:
                a = alt.strip()
                if a and a not in existing.alt_labels:
                    existing.alt_labels.append(a)
            if m.definition.strip() and not existing.definition:
                existing.definition = m.definition.strip()
            if m.extractor_id not in existing.extractors:
                existing.extractors.append(m.extractor_id)
            # Avoid exact duplicate evidence rows
            ev_key = (ev.doc_id, ev.segment_id, ev.start_char, ev.end_char, ev.extractor_id)
            seen_keys = {
                (e.doc_id, e.segment_id, e.start_char, e.end_char, e.extractor_id)
                for e in existing.evidence
            }
            if ev_key not in seen_keys:
                existing.evidence.append(ev)

    for cand in by_sig.values():
        cand.source_forms.sort()
        cand.alt_labels.sort()
        cand.extractors.sort()

    return list(by_sig.values())
