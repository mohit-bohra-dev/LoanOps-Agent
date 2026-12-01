"""EAKG Knowledge Studio promotion bridge (strict HITL — proposed only)."""

from __future__ import annotations

from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.semantic.release import register_domain
from packages.eakg.semantic.state import semantic_repository_id
from packages.vocab.models import VocabCandidateRecord
from packages.vocab.observability import (
    SCHEMA_VERSION,
    ObsContext,
    VocabObservability,
    emit_audit,
    record_metric_best_effort,
)
from packages.vocab.store import AbstractVocabStore, get_vocab_store


def candidate_to_semantic_proposal(
    cand: VocabCandidateRecord, *, domain: str
) -> dict[str, Any]:
    """Convert a VocabCandidateRecord to a `proposed` EAKG SemanticCandidate."""
    now = utc_now_iso()
    return {
        "candidate_id": cand.candidate_id,
        "domain": domain,
        "layer": "vocabulary",
        "kind": cand.kind,
        "label": cand.pref_label,
        "pref_label": cand.pref_label,
        "source_forms": list(cand.source_forms),
        "alt_labels": list(cand.alt_labels),
        "hidden_labels": list(cand.hidden_labels),
        "definition": cand.definition,
        "normalized_label": cand.normalized_label,
        "signature": cand.signature,
        "status": "proposed",
        "source": "deterministic_vocab",
        "proposed_by": ",".join(cand.extractors) or "vocab_platform",
        "confidence": cand.confidence,
        "composite_score": cand.composite_score,
        "signals": cand.signals.model_dump(),
        "ambiguous": cand.ambiguous,
        "suggested_layer": cand.triage.suggested_layer,
        "triage_reason": cand.triage.triage_reason,
        "definitions": [d.model_dump() for d in cand.definitions],
        "evidence": [e.model_dump() for e in cand.evidence],
        "duplicate_of_suggestions": [
            {
                "candidate_id": h.target_candidate_id,
                "label": h.target_label,
                "score": h.score,
                "relation_type": h.relation_type,
                "relation_confidence": h.confidence,
                "reason": h.reason,
                "requires_review": True,
                "origin": h.origin,
                "context": h.context.model_dump() if h.context is not None else None,
                "evidence_refs": list(h.evidence_refs),
            }
            for h in cand.duplicate_of_suggestions
        ],
        "created_at": now,
        "updated_at": now,
    }


def promote_run_candidates(
    *,
    run_id: str,
    domain: str | None = None,
    candidate_ids: list[str] | None = None,
    store: AbstractVocabStore | None = None,
    arts: AbstractEakgArtifactStore | None = None,
    obs: VocabObservability | None = None,
    obs_trace_id: str | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Push selected run candidates as `proposed` to `semantic:vocabulary:{domain}`."""
    vstore = store or get_vocab_store()
    eakg_arts = arts or get_eakg_artifact_store()
    eakg_arts.ensure_schema()

    run = vstore.get_run(run_id)
    if run is None:
        raise ValueError(f"Run not found: {run_id}")
    target_domain = (domain or run.domain).strip()
    if not target_domain:
        raise ValueError("domain required")

    all_cands = vstore.load_run_candidates(run_id)
    wanted = set(candidate_ids) if candidate_ids else None
    selected = [c for c in all_cands if wanted is None or c.candidate_id in wanted]

    repo_id = semantic_repository_id(target_domain, "vocabulary")
    written = 0
    for cand in selected:
        prop = candidate_to_semantic_proposal(cand, domain=target_domain)
        eakg_arts.append_proposal(repo_id, prop)
        written += 1

    register_domain(eakg_arts, target_domain)

    sample_ids = [c.candidate_id for c in selected[:10]]
    requested_count = len(candidate_ids) if candidate_ids is not None else len(all_cands)
    not_found_warn = candidate_ids is not None and written < len(candidate_ids)
    ctx = ObsContext(
        pipeline_run_id=run.pipeline_run_id,
        vocab_run_id=run_id,
        obs_trace_id=obs_trace_id,
        domain=target_domain,
        layer="vocabulary",
    )
    (obs or VocabObservability()).emit(
        "vocab.app",
        "stage_end",
        level="WARN" if not_found_warn else "INFO",
        ctx=ctx,
        stage_id="vocab.promote",
        status="warn" if not_found_warn else "ok",
        counts={"input": requested_count, "output": written, "promoted_count": written},
        refs={"candidate_id_sample": sample_ids, "target_repo": repo_id},
    )
    record_metric_best_effort(
        "vocab.promote.count",
        float(written),
        unit="1",
        attributes={
            "stage_id": "vocab.promote",
            "domain": target_domain,
            "layer": "vocabulary",
            "status": "warn" if not_found_warn else "ok",
        },
    )
    emit_audit(
        "semantic.vocab.promote",
        {
            "schema_version": SCHEMA_VERSION,
            "vocab_run_id": run_id,
            "domain": target_domain,
            "promoted_count": written,
            "candidate_id_sample": sample_ids,
            "target_repo": repo_id,
        },
        user_id=actor_id,
        session_id=obs_trace_id,
    )

    return {
        "status": "ok",
        "run_id": run_id,
        "domain": target_domain,
        "promoted_count": written,
        "target_layer": "vocabulary",
    }
