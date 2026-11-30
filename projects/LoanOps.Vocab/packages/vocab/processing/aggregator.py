"""Provenance-preserving aggregator across selected deterministic extractors."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from packages.eakg.semantic.state import normalize_label, quote_hash, signature
from packages.vocab.config_schema import CommonRunConfig
from packages.vocab.models import (
    CandidateEvidence,
    ContextualDefinition,
    DefinitionContext,
    RawMention,
    VocabCandidateRecord,
)
from packages.vocab.processing.normalizer import normalize_term


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def compute_definition_id(text: str, ctx: DefinitionContext) -> str:
    """Stable hash of normalized definition text + context dimensions."""
    norm_text = normalize_label(text) or text.strip().lower()
    key = "|".join(
        [
            norm_text,
            ctx.department.strip().lower(),
            ctx.domain.strip().lower(),
            ctx.application.strip().lower(),
            ctx.process.strip().lower(),
        ]
    )
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _merge_contextual_definition(
    defs: list[ContextualDefinition],
    new_def: ContextualDefinition,
) -> None:
    """Append or merge evidence_refs by definition_id; never overwrite distinct definitions."""
    for existing in defs:
        if existing.definition_id == new_def.definition_id:
            for ref in new_def.evidence_refs:
                if ref and ref not in existing.evidence_refs:
                    existing.evidence_refs.append(ref)
            return
    defs.append(new_def)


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
        ev_hash = quote_hash(m.quote)
        ev = CandidateEvidence(
            doc_id=m.doc_id,
            segment_id=m.segment_id,
            source_type=m.source_type,
            source_id=m.doc_id,
            locator=m.locator,
            start_char=m.start_char,
            end_char=m.end_char,
            quote=m.quote,
            quote_hash=ev_hash,
            extractor_id=m.extractor_id,
            extractor_version=m.extractor_version,
            extracted_at=now,
        )
        def_text = m.definition.strip()
        cdef: ContextualDefinition | None = None
        if def_text:
            def_ctx = m.context if m.context is not None else DefinitionContext(domain=config.domain)
            grounded = (
                bool(m.features.get("grounded", True)) if m.extractor_id == "llm_pass" else True
            )
            cdef = ContextualDefinition(
                definition_id=compute_definition_id(def_text, def_ctx),
                text=def_text,
                context=def_ctx,
                context_source=m.context_source,
                evidence_refs=[ev_hash],
                extraction_method=m.extractor_id,
                quote_grounded=grounded,
                status="unverified",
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
                definition=def_text,
                definitions=[cdef] if cdef is not None else [],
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
            if def_text and not existing.definition:
                existing.definition = def_text
            if cdef is not None:
                _merge_contextual_definition(existing.definitions, cdef)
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
