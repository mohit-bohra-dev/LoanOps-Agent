"""LLM-free vocabulary discovery entrypoint for LoanOps.Pipelines and CLI."""

from __future__ import annotations

from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.semantic.release import register_domain
from packages.eakg.semantic.state import (
    distinct_source_count,
    fold_candidates,
    semantic_repository_id,
)
from packages.vocab.bridge import candidate_to_semantic_proposal
from packages.vocab.config_schema import CommonRunConfig, RunRequestConfig
from packages.vocab.models import ExtractorId
from packages.vocab.observability import ObsContext, record_metric_best_effort
from packages.vocab.orchestrator import ExtractionOrchestrator
from packages.vocab.termhood import SCORING_VERSION


async def run_vocabulary_discovery(params: dict[str, Any]) -> dict[str, Any]:
    """Run deterministic LLM-free vocabulary discovery and propose to Knowledge Studio."""
    domain = str(params.get("domain") or "").strip()
    if not domain:
        return {"status": "failed", "error": "domain required", "candidates_written": 0}

    arts: AbstractEakgArtifactStore = params.get("_arts") or get_eakg_artifact_store()
    arts.ensure_schema()

    space_keys_raw = params.get("space_keys")
    space_keys = (
        [str(s) for s in space_keys_raw]
        if isinstance(space_keys_raw, list) and space_keys_raw
        else None
    )
    max_sections = int(params.get("max_sections") or 50)
    queue_cap = int(params.get("queue_cap") or 200)
    dry_run = bool(params.get("dry_run") or False)
    force = bool(params.get("force") or False)
    scoring_version = str(params.get("scoring_version") or SCORING_VERSION)
    similarity_threshold = float(params.get("similarity_threshold") or 0.84)
    save_extraction_run = bool(
        params.get("save_extraction_run")
        if params.get("save_extraction_run") is not None
        else True
    )
    enable_structured = bool(params.get("enable_structured") or False)
    rebuild_structured_index = bool(params.get("rebuild_structured_index") or False)
    debug_trace = bool(params.get("debug_trace") or False)
    raw_prid = params.get("_pipeline_run_id")
    pipeline_run_id = str(raw_prid) if raw_prid else None

    raw_extractors = params.get("extractors")
    selected: list[ExtractorId] = (
        list(raw_extractors)
        if isinstance(raw_extractors, list) and raw_extractors
        else ["regex_rules", "cvalue", "yake_ext", "rake_ext"]
    )

    orch = ExtractionOrchestrator(arts=arts)
    req = RunRequestConfig(
        selected_extractors=selected,
        common_config=CommonRunConfig(
            domain=domain,
            source_types=["sop_page", "confluence_page"],
            space_keys=space_keys,
            max_sections=max_sections,
            rapidfuzz_threshold=similarity_threshold,
            queue_cap=queue_cap,
            scoring_version=scoring_version,
            save_extraction_run=save_extraction_run,
            enable_structured=enable_structured,
            rebuild_structured_index=rebuild_structured_index,
            debug_trace=debug_trace,
        ),
    )

    if dry_run:
        val = orch.validate(req)
        return {
            "status": "ok" if val.valid else "failed",
            "dry_run": True,
            "layer": "vocabulary",
            "section_count": val.estimated_segments,
            "candidates_written": 0,
            "queue_cap": queue_cap,
            "warnings": val.warnings,
        }

    run, candidates = orch.execute_run(req, pipeline_run_id=pipeline_run_id)
    if run.segment_count == 0:
        return {
            "status": "failed",
            "error": "no_sop_sections: run crawl_confluence_spaces first",
            "candidates_written": 0,
            "dry_run": False,
        }

    ctx = ObsContext(
        pipeline_run_id=pipeline_run_id,
        vocab_run_id=run.run_id,
        domain=domain,
        layer="vocabulary",
        debug=debug_trace,
    )
    repo_id = semantic_repository_id(domain, "vocabulary")
    existing = fold_candidates(
        arts.read_proposals(repo_id), arts.read_decisions(), domain=domain, layer="vocabulary"
    )
    written = 0
    suppressed = 0
    written_sample: list[str] = []
    with orch.obs.stage(ctx, "vocab.discovery.propose_write") as st_prop:
        for cand in candidates:
            prior = existing.get(cand.signature)
            if prior is not None and prior.status == "rejected":
                ev_dicts = [e.model_dump() for e in cand.evidence]
                grew = distinct_source_count(ev_dicts) >= prior.evidence_page_count + 3
                if not (force or grew):
                    suppressed += 1
                    continue
            arts.append_proposal(repo_id, candidate_to_semantic_proposal(cand, domain=domain))
            written += 1
            if len(written_sample) < 10:
                written_sample.append(cand.candidate_id)
        st_prop.counts = {
            "input": len(candidates),
            "output": written,
            "written": written,
            "suppressed_rejected": suppressed,
        }
        st_prop.refs = {"candidate_id_sample": written_sample}
        if (written > 0 and suppressed / written > 3) or (written == 0 and suppressed > 0):
            st_prop.status = "warn"
            st_prop.level = "WARN"

    record_metric_best_effort(
        "vocab.discovery.written",
        float(written),
        unit="1",
        attributes={"stage_id": "vocab.discovery.propose_write", "domain": domain, "layer": "vocabulary", "status": "ok"},
    )
    record_metric_best_effort(
        "vocab.discovery.suppressed",
        float(suppressed),
        unit="1",
        attributes={"stage_id": "vocab.discovery.propose_write", "domain": domain, "layer": "vocabulary", "status": "ok"},
    )

    structured_report: dict[str, Any] = {}
    if enable_structured:
        from packages.vocab.structured_vocab import run_structured_corroboration

        with orch.obs.stage(ctx, "vocab.structured.corroborate") as st_struct:
            index_report: dict[str, Any] = {}
            if rebuild_structured_index:
                from packages.vocab.structured_index_build import build_structured_index

                index_report = build_structured_index({**params, "_arts": arts})
            structured_report = await run_structured_corroboration({**params, "_arts": arts})
            if index_report:
                structured_report = {**structured_report, "index_build": index_report}
            matched = int(structured_report.get("corroborated") or 0)
            total_syms = int(structured_report.get("symbols_considered") or matched)
            st_struct.counts = {
                "input": total_syms,
                "output": matched,
                "matched": matched,
                "unmatched": max(0, total_syms - matched),
            }
            st_struct.refs = {"repository_id": repo_id}

    register_domain(arts, domain)
    return {
        "status": "ok" if run.status in {"completed", "partial_success"} else "failed",
        "dry_run": False,
        "layer": "vocabulary",
        "domain": domain,
        "run_id": run.run_id,
        "pipeline_run_id": pipeline_run_id,
        "section_count": run.segment_count,
        "candidates_scored": len(candidates),
        "candidates_written": written,
        "candidates_suppressed": suppressed,
        "queue_cap": queue_cap,
        "scoring_version": scoring_version,
        "structured": structured_report,
        "extraction_run_id": run.run_id,
    }
