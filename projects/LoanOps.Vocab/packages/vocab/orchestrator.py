"""Dynamic extraction orchestrator with fault isolation, cancel, presets, and diff."""

from __future__ import annotations

import csv
import io
import json
import secrets
import threading
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from packages.eakg.artifact_store import AbstractEakgArtifactStore
from packages.vocab.config_schema import (
    EXTRACTOR_CONFIG_MODELS,
    RunRequestConfig,
    ValidationReport,
    validate_run_config,
)
from packages.vocab.extraction_runs import EXTRACTOR_VERSION, write_extraction_run
from packages.vocab.extractors.base import ExtractorRegistry, default_registry
from packages.vocab.ingest import DocumentIngestionService
from packages.vocab.models import (
    DocumentSegment,
    ExtractorRunSummary,
    RawMention,
    RunStatus,
    VocabCandidateRecord,
    VocabPresetRecord,
    VocabRunRecord,
)
from packages.vocab.triage import classify_candidates
from packages.vocab.observability import (
    ObsContext,
    VocabObservability,
    format_error,
    record_metric_best_effort,
)
from packages.vocab.processing.aggregator import aggregate_mentions
from packages.vocab.processing.context_resolver import resolve_mention_contexts
from packages.vocab.processing.relations import annotate_relation_hints
from packages.vocab.processing.scorer import score_vocab_candidates
from packages.vocab.store import AbstractVocabStore, get_vocab_store


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _new_id(prefix: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}-{stamp}-{secrets.token_hex(3)}"


class ExtractionOrchestrator:
    """Runs only user-selected deterministic extractors with full provenance."""

    def __init__(
        self,
        *,
        store: AbstractVocabStore | None = None,
        registry: ExtractorRegistry | None = None,
        arts: AbstractEakgArtifactStore | None = None,
        obs: VocabObservability | None = None,
    ) -> None:
        self.store = store or get_vocab_store()
        self.registry = registry or default_registry()
        self.arts = arts
        self.ingest_svc = DocumentIngestionService(arts=arts)
        self.obs = obs or VocabObservability()
        self._cancel_events: dict[str, threading.Event] = {}

    def validate(self, request: RunRequestConfig) -> ValidationReport:
        """Dry-run validation of extractors, parameters, health, and workload."""
        segments = self.ingest_svc.ingest(
            source_types=request.common_config.source_types,
            space_keys=request.common_config.space_keys,
            max_sections=request.common_config.max_sections,
            inline_texts=request.inline_texts,
        )
        est_chars = sum(len(s.text) for s in segments)
        return validate_run_config(
            request,
            available_extractors=self.registry.metadata_map(),
            estimated_segments=len(segments),
            estimated_chars=est_chars,
        )

    def cancel_run(self, run_id: str) -> bool:
        accepted = False
        ev = self._cancel_events.get(run_id)
        if ev is not None:
            ev.set()
            accepted = True
        else:
            run = self.store.get_run(run_id)
            if run and run.status in {"queued", "validating", "ingesting", "extracting", "aggregating"}:
                run.status = "cancelled"
                run.updated_at = _utc_now()
                self.store.save_run(run)
                accepted = True
        ctx = ObsContext(vocab_run_id=run_id)
        self.obs.emit(
            "vocab.app",
            "stage_end",
            level="INFO",
            ctx=ctx,
            stage_id="vocab.cancel",
            status="ok" if accepted else "warn",
            counts={"output": 1 if accepted else 0},
            accepted=accepted,
        )
        return accepted

    def execute_run(
        self,
        request: RunRequestConfig,
        *,
        run_id: str | None = None,
        runs_root: Path | None = None,
        pipeline_run_id: str | None = None,
        obs_trace_id: str | None = None,
        obs_context: Literal["run", "eval"] = "run",
    ) -> tuple[VocabRunRecord, list[VocabCandidateRecord]]:
        """Execute a complete deterministic extraction run."""
        rid = run_id or _new_id("vrun")
        run_t0 = time.perf_counter()
        cancel_ev = threading.Event()
        self._cancel_events[rid] = cancel_ev
        now = _utc_now()
        ctx = ObsContext(
            pipeline_run_id=pipeline_run_id,
            vocab_run_id=rid,
            obs_trace_id=obs_trace_id,
            domain=request.common_config.domain,
            layer="vocabulary",
            context=obs_context,
            debug=bool(request.common_config.debug_trace),
        )

        run = VocabRunRecord(
            run_id=rid,
            pipeline_run_id=pipeline_run_id,
            domain=request.common_config.domain,
            status="validating",
            selected_extractors=list(request.selected_extractors),
            common_config=request.common_config.model_dump(),
            extractor_configs=request.extractor_configs,
            preset_id=request.preset_id,
            created_at=now,
            updated_at=now,
        )
        self.store.save_run(run)
        self.obs.emit(
            "vocab.app",
            "run_started",
            level="INFO",
            ctx=ctx,
            stage_id="vocab.run_start",
            status="started",
            counts={
                "selected_extractors": len(run.selected_extractors),
                "inline_count": len(request.inline_texts),
                "inline_chars": sum(len(str(x.get("text", ""))) for x in request.inline_texts),
            },
            extractors=run.selected_extractors,
        )

        try:
            with self.obs.stage(ctx, "vocab.validate") as st_val:
                report = validate_run_config(
                    request, available_extractors=self.registry.metadata_map()
                )
                st_val.counts = {
                    "input": len(request.selected_extractors),
                    "errors": len(report.errors),
                    "warnings": len(report.warnings),
                }
                st_val.versions = {"config_schema": "1"}
                if not report.valid:
                    st_val.status = "failed"
                    st_val.level = "ERROR"

            run.warnings = list(report.warnings)
            if not report.valid:
                run.status = "failed"
                run.error = "; ".join(report.errors)
                run.updated_at = _utc_now()
                self.store.save_run(run)
                self.obs.emit(
                    "vocab.app",
                    "stage_end",
                    level="ERROR",
                    ctx=ctx,
                    stage_id="vocab.run_end",
                    status="failed",
                    duration_ms=round((time.perf_counter() - run_t0) * 1000.0, 2),
                    counts={"output": 0, "ok": 0, "failed": 0, "cancelled": 0},
                    error={"class": "ValidationError", "message": run.error[:200]},
                )
                return run, []

            run.status = "ingesting"
            run.updated_at = _utc_now()
            self.store.save_run(run)

            with self.obs.stage(ctx, "vocab.ingest", emit_start=True) as st_ing:
                segments: list[DocumentSegment] = self.ingest_svc.ingest(
                    source_types=request.common_config.source_types,
                    space_keys=request.common_config.space_keys,
                    max_sections=request.common_config.max_sections,
                    inline_texts=request.inline_texts,
                )
                run.document_count = len({s.doc_id for s in segments})
                run.segment_count = len(segments)
                self.store.save_run_segments(rid, segments)
                st_ing.counts = {
                    "input": len(request.common_config.source_types),
                    "output": len(segments),
                    "documents": run.document_count,
                    "segments": len(segments),
                    "chars": sum(len(s.text) for s in segments),
                }
                st_ing.refs = {"doc_id_sample": sorted({s.doc_id for s in segments})[:5]}
                if len(segments) == 0:
                    st_ing.status = "warn"
                    st_ing.level = "WARN"

            if cancel_ev.is_set():
                run.status = "cancelled"
                run.updated_at = _utc_now()
                self.store.save_run(run)
                self.obs.emit(
                    "vocab.app",
                    "stage_end",
                    level="WARN",
                    ctx=ctx,
                    stage_id="vocab.run_end",
                    status="cancelled",
                    duration_ms=round((time.perf_counter() - run_t0) * 1000.0, 2),
                    counts={"output": 0, "ok": 0, "failed": 0, "cancelled": 1},
                )
                return run, []

            run.status = "extracting"
            run.updated_at = _utc_now()
            self.store.save_run(run)

            all_mentions: list[RawMention] = []
            by_extractor_raw: dict[str, list[dict[str, Any]]] = {}
            summaries: list[ExtractorRunSummary] = []

            for ext_id in dict.fromkeys(request.selected_extractors):
                if cancel_ev.is_set():
                    summaries.append(
                        ExtractorRunSummary(
                            extractor_id=ext_id,
                            tool_version="",
                            status="cancelled",
                        )
                    )
                    continue
                plugin = self.registry.get(ext_id)
                if plugin is None:
                    summaries.append(
                        ExtractorRunSummary(
                            extractor_id=ext_id,
                            tool_version="",
                            status="failed",
                            error=f"Unknown extractor {ext_id}",
                        )
                    )
                    continue

                cfg_model = EXTRACTOR_CONFIG_MODELS[ext_id]
                norm_cfg = cfg_model.model_validate(
                    request.extractor_configs.get(ext_id, {})
                ).model_dump()
                t0 = time.perf_counter()
                try:
                    with self.obs.stage(
                        ctx,
                        f"vocab.extract.{ext_id}",
                        emit_start=True,
                        extractor_id=ext_id,
                    ) as st_ext:
                        mentions = plugin.extract(segments, norm_cfg, cancel_event=cancel_ev)
                        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                        unique_terms = len({m.surface_form.strip().lower() for m in mentions})
                        st_ext.counts = {
                            "input": len(segments),
                            "output": len(mentions),
                            "unique_terms": unique_terms,
                        }
                        ext_versions: dict[str, Any] = {"tool_version": plugin.version}
                        if ext_id == "spacy_np":
                            ext_versions["spacy_model"] = str(norm_cfg.get("model_name") or "")
                        st_ext.versions = ext_versions

                    all_mentions.extend(mentions)
                    by_extractor_raw[ext_id] = [
                        {
                            "label": m.surface_form,
                            "kind": m.kind,
                            "definition": m.definition,
                            "alt_labels": m.alt_labels,
                            "source": ext_id,
                            "composite_score": m.raw_score,
                            "evidence": [
                                {
                                    "doc_id": m.doc_id,
                                    "section_key": m.segment_id,
                                    "quote": m.quote,
                                    "locator": m.locator,
                                }
                            ],
                        }
                        for m in mentions
                    ]
                    summaries.append(
                        ExtractorRunSummary(
                            extractor_id=ext_id,
                            tool_version=plugin.version,
                            config=norm_cfg,
                            status="completed",
                            duration_ms=dur_ms,
                            mention_count=len(mentions),
                            unique_terms=unique_terms,
                        )
                    )
                    record_metric_best_effort(
                        "vocab.extractor.mentions",
                        float(len(mentions)),
                        unit="1",
                        attributes={
                            "stage_id": f"vocab.extract.{ext_id}",
                            "extractor_id": ext_id,
                            "domain": ctx.domain,
                            "layer": ctx.layer,
                            "status": "ok",
                        },
                    )
                except Exception as exc:  # noqa: BLE001 — fault isolation per extractor
                    dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    err_info = format_error(exc)
                    summaries.append(
                        ExtractorRunSummary(
                            extractor_id=ext_id,
                            tool_version=plugin.version,
                            config=norm_cfg,
                            status="failed",
                            duration_ms=dur_ms,
                            error=err_info["message"],
                        )
                    )
                    record_metric_best_effort(
                        "vocab.extractor.failures",
                        1.0,
                        unit="1",
                        attributes={
                            "stage_id": f"vocab.extract.{ext_id}",
                            "extractor_id": ext_id,
                            "domain": ctx.domain,
                            "layer": ctx.layer,
                            "status": "failed",
                        },
                    )

            run.extractor_summaries = summaries

            if cancel_ev.is_set():
                run.status = "cancelled"
                run.updated_at = _utc_now()
                self.store.save_run(run)
                self.obs.emit(
                    "vocab.app",
                    "stage_end",
                    level="WARN",
                    ctx=ctx,
                    stage_id="vocab.run_end",
                    status="cancelled",
                    duration_ms=round((time.perf_counter() - run_t0) * 1000.0, 2),
                    counts={"output": 0, "ok": 0, "failed": 0, "cancelled": 1},
                )
                return run, []

            run.status = "aggregating"
            run.updated_at = _utc_now()
            self.store.save_run(run)

            with self.obs.stage(ctx, "vocab.context") as st_ctx:
                ctx_counts = resolve_mention_contexts(
                    all_mentions,
                    segments,
                    domain=request.common_config.domain,
                    enable_llm_fallback=request.common_config.enable_context_llm_fallback,
                )
                st_ctx.counts = ctx_counts
                st_ctx.versions = {"context_resolver": "v1"}

            with self.obs.stage(ctx, "vocab.aggregate") as st_agg:
                candidates = aggregate_mentions(all_mentions, config=request.common_config)
                st_agg.counts = {"input": len(all_mentions), "output": len(candidates)}
                st_agg.versions = {"normalizer_version": "v2"}

            if request.common_config.classify_relations:
                with self.obs.stage(ctx, "vocab.relations") as st_rel:
                    max_pairs = request.common_config.classify_max_pairs or 200
                    annotate_relation_hints(
                        candidates,
                        threshold=request.common_config.rapidfuzz_threshold,
                        numeric_code_guard=request.common_config.numeric_code_guard,
                        max_pairs=max_pairs,
                    )
                    hints_count = sum(len(c.duplicate_of_suggestions) for c in candidates)
                    st_rel.counts = {
                        "input": min(len(candidates), max_pairs),
                        "output": hints_count,
                    }
                    st_rel.versions = {
                        "rapidfuzz_threshold": request.common_config.rapidfuzz_threshold
                    }
                    if len(candidates) > max_pairs:
                        st_rel.status = "warn"
                        st_rel.level = "WARN"

            with self.obs.stage(ctx, "vocab.score") as st_score:
                candidates = score_vocab_candidates(
                    candidates, segments=segments, config=request.common_config
                )
                st_score.counts = {
                    "input": len(candidates),
                    "output": len(candidates),
                    "above_queue_cap": max(0, len(candidates) - request.common_config.queue_cap),
                }
                st_score.versions = {"scoring_version": request.common_config.scoring_version}

            with self.obs.stage(ctx, "vocab.triage") as st_triage:
                classify_candidates(candidates)
                triage_counts = Counter(c.triage.suggested_layer for c in candidates)
                st_triage.counts = {
                    "input": len(candidates),
                    "output": len(candidates),
                    **{f"suggested_{k}": v for k, v in triage_counts.items()},
                }

            with self.obs.stage(ctx, "vocab.persist") as st_persist:
                self.store.save_run_candidates(rid, candidates)
                st_persist.counts = {"input": len(candidates), "output": len(candidates)}
                st_persist.versions = {"store_backend": type(self.store).__name__}

            if request.common_config.save_extraction_run:
                with self.obs.stage(ctx, "vocab.extraction_run") as st_er:
                    er_meta = write_extraction_run(
                        domain=request.common_config.domain,
                        by_extractor=by_extractor_raw,
                        candidates=[c.model_dump() for c in candidates],
                        arts=self.arts,
                        run_id=rid,
                        runs_root=runs_root,
                        page_ids=sorted({s.doc_id for s in segments}),
                        section_count=len(segments),
                        scoring_version=request.common_config.scoring_version,
                        params_snapshot=request.common_config.model_dump(),
                    )
                    st_er.counts = {"input": len(candidates), "output": 1}
                    st_er.versions = {"EXTRACTOR_VERSION": EXTRACTOR_VERSION}
                    run_dir_ref = er_meta.get("run_dir") if isinstance(er_meta, dict) else None
                    if run_dir_ref:
                        st_er.refs = {"path": str(run_dir_ref)}

            ok_count = sum(1 for s in summaries if s.status == "completed")
            fail_count = sum(1 for s in summaries if s.status == "failed")
            cancel_count = sum(1 for s in summaries if s.status == "cancelled")
            final_status: RunStatus = "completed"
            if ok_count == 0 and fail_count > 0:
                final_status = "failed"
            elif fail_count > 0:
                final_status = "partial_success"

            run.status = final_status
            run.candidate_count = len(candidates)
            run.completed_at = _utc_now()
            run.updated_at = run.completed_at
            self.store.save_run(run)
            total_dur_ms = round((time.perf_counter() - run_t0) * 1000.0, 2)
            end_level: Literal["INFO", "WARN", "ERROR"] = (
                "ERROR"
                if final_status == "failed"
                else ("WARN" if final_status == "partial_success" else "INFO")
            )
            self.obs.emit(
                "vocab.app",
                "stage_end",
                level=end_level,
                ctx=ctx,
                stage_id="vocab.run_end",
                status=final_status,
                duration_ms=total_dur_ms,
                counts={
                    "output": len(candidates),
                    "ok": ok_count,
                    "failed": fail_count,
                    "cancelled": cancel_count,
                },
                versions={
                    "extractors": {s.extractor_id: s.tool_version for s in summaries}
                },
            )
            record_metric_best_effort(
                "vocab.run.candidates",
                float(len(candidates)),
                unit="1",
                attributes={
                    "stage_id": "vocab.run_end",
                    "domain": ctx.domain,
                    "layer": ctx.layer,
                    "status": final_status,
                },
            )
            return run, candidates
        finally:
            self._cancel_events.pop(rid, None)

    def compare_runs(self, run_a_id: str, run_b_id: str) -> dict[str, Any]:
        """Compare two runs: Jaccard overlap, added/removed terms, yield & score deltas."""
        run_a = self.store.get_run(run_a_id)
        run_b = self.store.get_run(run_b_id)
        if run_a is None or run_b is None:
            raise ValueError("Both run_a and run_b must exist")
        cands_a = self.store.load_run_candidates(run_a_id)
        cands_b = self.store.load_run_candidates(run_b_id)
        map_a = {c.normalized_label: c for c in cands_a}
        map_b = {c.normalized_label: c for c in cands_b}
        set_a = set(map_a)
        set_b = set(map_b)
        union = set_a | set_b
        inter = set_a & set_b
        jaccard = round(len(inter) / len(union), 4) if union else 0.0

        score_shifts: list[dict[str, Any]] = []
        for term in sorted(inter):
            da = map_a[term].composite_score
            db = map_b[term].composite_score
            if abs(db - da) >= 0.01:
                score_shifts.append(
                    {
                        "normalized_label": term,
                        "base_score": da,
                        "target_score": db,
                        "delta": round(db - da, 4),
                    }
                )
        score_shifts.sort(key=lambda x: -abs(float(x["delta"])))

        ext_a = {s.extractor_id: s.mention_count for s in run_a.extractor_summaries}
        ext_b = {s.extractor_id: s.mention_count for s in run_b.extractor_summaries}
        yield_delta = {
            k: {
                "base_mentions": ext_a.get(k, 0),
                "target_mentions": ext_b.get(k, 0),
                "delta": ext_b.get(k, 0) - ext_a.get(k, 0),
            }
            for k in sorted(set(ext_a) | set(ext_b))
        }

        return {
            "base_run_id": run_a_id,
            "target_run_id": run_b_id,
            "base_count": len(cands_a),
            "target_count": len(cands_b),
            "overlap_count": len(inter),
            "jaccard_overlap": jaccard,
            "added_terms": sorted(set_b - set_a)[:100],
            "removed_terms": sorted(set_a - set_b)[:100],
            "extractor_yield_delta": yield_delta,
            "score_shifts": score_shifts[:50],
        }

    def export_candidates(self, run_id: str, *, fmt: str = "json") -> tuple[str, str]:
        """Export candidates as JSON, CSV, or SKOS Turtle for steward review."""
        cands = self.store.load_run_candidates(run_id)
        if fmt == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(
                [
                    "candidate_id",
                    "pref_label",
                    "normalized_label",
                    "kind",
                    "composite_score",
                    "extractors",
                    "definition",
                    "evidence_count",
                ]
            )
            for c in cands:
                writer.writerow(
                    [
                        c.candidate_id,
                        c.pref_label,
                        c.normalized_label,
                        c.kind,
                        c.composite_score,
                        "|".join(c.extractors),
                        c.definition,
                        len(c.evidence),
                    ]
                )
            return buf.getvalue(), "text/csv"

        if fmt == "skos_ttl":
            lines = [
                "@prefix skos: <http://www.w3.org/2004/02/skos/core#> .",
                "@prefix loanops: <https://loanops.internal/vocab/> .",
                "",
            ]
            for c in cands:
                slug = c.candidate_id[:16]
                pref = c.pref_label.replace('"', '\\"')
                lines.append(f"loanops:{slug} a skos:Concept ;")
                lines.append(f'    skos:prefLabel "{pref}"@en ;')
                if c.definition:
                    defn = c.definition.replace('"', '\\"')
                    lines.append(f'    skos:definition "{defn}"@en ;')
                for alt in c.alt_labels:
                    lines.append(f'    skos:altLabel "{alt.replace(chr(34), "")}"@en ;')
                lines[-1] = lines[-1].rstrip(" ;") + " ."
                lines.append("")
            return "\n".join(lines), "text/turtle"

        return (
            json.dumps([c.model_dump() for c in cands], indent=2, ensure_ascii=False),
            "application/json",
        )

    def save_preset(
        self,
        *,
        name: str,
        description: str,
        selected_extractors: list[str],
        common_config: dict[str, object],
        extractor_configs: dict[str, dict[str, object]],
    ) -> VocabPresetRecord:
        now = _utc_now()
        preset = VocabPresetRecord(
            preset_id=_new_id("preset"),
            name=name,
            description=description,
            version=1,
            selected_extractors=selected_extractors,
            common_config=common_config,
            extractor_configs=extractor_configs,
            created_at=now,
            updated_at=now,
        )
        return self.store.save_preset(preset)
