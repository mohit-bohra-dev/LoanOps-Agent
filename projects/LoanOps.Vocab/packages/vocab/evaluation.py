"""Golden Evaluation Service: 5-way extractor benchmark + regression gate."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import UTC, datetime
from typing import Any

from packages.vocab.config_schema import CommonRunConfig, RunRequestConfig
from packages.vocab.eval_metrics import Grade, vocab_eval_report
from packages.vocab.models import ExtractorId
from packages.vocab.observability import ObsContext, record_metric_best_effort
from packages.vocab.orchestrator import ExtractionOrchestrator

FIVE_WAY_BENCHMARKS: list[tuple[str, list[ExtractorId]]] = [
    ("regex_only", ["regex_rules"]),
    ("spacy_only", ["spacy_np"]),
    ("cvalue_only", ["cvalue"]),
    ("yake_rake", ["yake_ext", "rake_ext"]),
    ("hybrid_ensemble", ["regex_rules", "cvalue", "yake_ext", "rake_ext"]),
]


def _gold_sha256(gold_grades: dict[str, Grade]) -> str:
    canonical = json.dumps(gold_grades, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class EvaluationService:
    """Runs golden benchmarks across extractor combinations without LLMs."""

    def __init__(self, orchestrator: ExtractionOrchestrator) -> None:
        self.orchestrator = orchestrator

    def _prev_hybrid_f1(self, domain: str) -> float | None:
        try:
            prev_runs = self.orchestrator.store.list_eval_runs(domain=domain)
        except Exception:  # noqa: BLE001
            return None
        for row in prev_runs:
            results_raw = row.get("results")
            if not isinstance(results_raw, list):
                continue
            for res in results_raw:
                if isinstance(res, dict) and res.get("benchmark") == "hybrid_ensemble":
                    m = res.get("metrics") or {}
                    if isinstance(m, dict) and m.get("partial_f1") is not None:
                        return float(m["partial_f1"])
        return None

    def run_five_way_benchmark(
        self,
        *,
        domain: str,
        gold_grades: dict[str, Grade],
        inline_texts: list[dict[str, str]] | None = None,
        source_types: list[str] | None = None,
        obs_trace_id: str | None = None,
    ) -> dict[str, Any]:
        """Benchmark 5 deterministic extractor combinations against golden grades."""
        eval_id = f"eval-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
        gold_hash = _gold_sha256(gold_grades)
        prev_hybrid_f1 = self._prev_hybrid_f1(domain)
        results: list[dict[str, Any]] = []
        child_run_ids: list[str] = []

        for label, extractors in FIVE_WAY_BENCHMARKS:
            t0 = time.perf_counter()
            req = RunRequestConfig(
                selected_extractors=extractors,
                common_config=CommonRunConfig(
                    domain=domain,
                    source_types=source_types or ["sop_page", "confluence_page"],
                    save_extraction_run=False,
                ),
                inline_texts=inline_texts or [],
            )
            run, candidates = self.orchestrator.execute_run(
                req,
                obs_trace_id=obs_trace_id,
                obs_context="eval",
            )
            child_run_ids.append(run.run_id)
            wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            cand_dicts = [c.model_dump() for c in candidates]
            metrics = vocab_eval_report(cand_dicts, gold_grades)
            ext_versions = {s.extractor_id: s.tool_version for s in run.extractor_summaries}

            ev_val = float(metrics.get("evidence_validity") or 1.0)
            partial_f1 = float(metrics.get("partial_f1") or 0.0)
            slo_warn = ev_val < 0.95 or (
                label == "hybrid_ensemble"
                and prev_hybrid_f1 is not None
                and prev_hybrid_f1 > 0.0
                and partial_f1 < prev_hybrid_f1 * 0.80
            )
            ctx = ObsContext(
                vocab_run_id=run.run_id,
                obs_trace_id=obs_trace_id,
                domain=domain,
                layer="vocabulary",
                context="eval",
            )
            self.orchestrator.obs.emit(
                "vocab.eval",
                "stage_end",
                level="WARN" if slo_warn else "INFO",
                ctx=ctx,
                stage_id="vocab.eval.benchmark",
                status="warn" if slo_warn else "ok",
                duration_ms=wall_ms,
                counts={"output": len(candidates)},
                versions={"extractors": ext_versions},
                eval_id=eval_id,
                benchmark=label,
                extractors=list(extractors),
                metrics=metrics,
            )
            record_metric_best_effort(
                "vocab.eval.partial_f1",
                partial_f1,
                unit="1",
                attributes={
                    "stage_id": "vocab.eval.benchmark",
                    "domain": domain,
                    "layer": "vocabulary",
                    "status": "warn" if slo_warn else "ok",
                },
            )
            results.append(
                {
                    "benchmark": label,
                    "extractors": list(extractors),
                    "vocab_run_id": run.run_id,
                    "status": run.status,
                    "wall_time_ms": wall_ms,
                    "candidate_count": len(candidates),
                    "metrics": metrics,
                }
            )

        best = max(
            results,
            key=lambda r: float(r["metrics"].get("partial_f1") or 0.0),
        )
        payload: dict[str, Any] = {
            "eval_id": eval_id,
            "domain": domain,
            "gold_sha256": gold_hash,
            "gold_size": len(gold_grades),
            "child_vocab_run_ids": child_run_ids,
            "created_at": datetime.now(UTC).isoformat(),
            "best_benchmark": best["benchmark"],
            "results": results,
        }
        self.orchestrator.store.save_eval_run(eval_id, payload)
        sum_ctx = ObsContext(
            obs_trace_id=obs_trace_id,
            domain=domain,
            layer="vocabulary",
            context="eval",
        )
        self.orchestrator.obs.emit(
            "vocab.eval",
            "stage_end",
            level="INFO",
            ctx=sum_ctx,
            stage_id="vocab.eval.summary",
            status="ok",
            counts={"output": len(results), "gold_size": len(gold_grades)},
            eval_id=eval_id,
            best_benchmark=best["benchmark"],
            gold_sha256=gold_hash,
            child_vocab_run_ids=child_run_ids,
        )
        return payload
