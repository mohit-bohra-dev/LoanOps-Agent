"""Tests for ADR-037 Vocabulary & Ontology Pipeline Observability."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.vocab.bridge import promote_run_candidates
from packages.vocab.config_schema import CommonRunConfig, RunRequestConfig
from packages.vocab.discovery import run_vocabulary_discovery
from packages.vocab.evaluation import EvaluationService
from packages.vocab.observability import (
    DENYLIST_KEYS,
    SCHEMA_VERSION,
    ObsContext,
    VocabObservability,
    emit_audit,
    format_error,
    record_metric_best_effort,
)
from packages.vocab.orchestrator import ExtractionOrchestrator
from packages.vocab.store import FileVocabStore


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_denylist_redaction_and_error_truncation(tmp_path: Path) -> None:
    obs = VocabObservability(log_dir=tmp_path)
    ctx = ObsContext(
        pipeline_run_id="run_20261128_000001_abcd",
        vocab_run_id="vrun-test-1",
        domain="escrow",
    )
    secret_quote = "SECRET_VERBATIM_QUOTE_VALUE"
    secret_text = "SECRET_FULL_SEGMENT_TEXT"
    rec = obs.emit(
        "vocab.app",
        "stage_end",
        ctx=ctx,
        stage_id="vocab.extract.regex_rules",
        status="ok",
        quote=secret_quote,
        text=secret_text,
        surface_form="SECRET_SURFACE",
        definition="SECRET_DEF",
        section_text="SECRET_SEC",
        prompt="SECRET_PROMPT",
        response="SECRET_RESPONSE",
        raw_body="SECRET_RAW",
        inline_texts=[{"text": "SECRET_INLINE"}],
        counts={"output": 3, "quote": "NESTED_SECRET_QUOTE"},
        refs={"doc_id": "doc-1", "contact": "alice@example.com 123-45-6789"},
    )
    assert rec["schema_version"] == SCHEMA_VERSION
    for k in DENYLIST_KEYS:
        assert k not in rec
    app_lines = _read_jsonl(tmp_path / "vocab_app.jsonl")
    assert len(app_lines) == 1
    dumped = json.dumps(app_lines[0])
    assert secret_quote not in dumped
    assert secret_text not in dumped
    assert "NESTED_SECRET_QUOTE" not in dumped
    assert "[REDACTED_EMAIL]" in dumped
    assert "[REDACTED_SSN]" in dumped

    long_exc = ValueError("x" * 500 + " user@corp.com")
    err = format_error(long_exc)
    assert err["class"] == "ValueError"
    assert len(err["message"]) <= 200


def test_orchestrator_emits_schema_v1_stages(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    store = FileVocabStore(root=tmp_path / "vocab_store")
    arts = FileEakgArtifactStore(
        tmp_path / "eakg_store", registry_path=tmp_path / "eakg_store" / "registry.json"
    )
    obs = VocabObservability(log_dir=log_dir)
    orch = ExtractionOrchestrator(store=store, arts=arts, obs=obs)

    req = RunRequestConfig(
        selected_extractors=["regex_rules", "yake_ext"],
        common_config=CommonRunConfig(
            domain="escrow",
            save_extraction_run=True,
        ),
        inline_texts=[
            {
                "doc_id": "doc-escrow-1",
                "title": "Escrow Balance",
                "text": "Escrow Balance (EB) is the funds held in reserve for taxes and insurance.",
            }
        ],
    )
    run, cands = orch.execute_run(
        req,
        runs_root=tmp_path / "extraction_runs",
        pipeline_run_id="run_20261128_120000_beef",
        obs_trace_id="trace-1234",
    )
    assert run.pipeline_run_id == "run_20261128_120000_beef"
    assert run.status == "completed"
    assert len(cands) > 0

    app_events = _read_jsonl(log_dir / "vocab_app.jsonl")
    metric_events = _read_jsonl(log_dir / "vocab_run_metrics.jsonl")
    all_stages = {e.get("stage_id") for e in [*app_events, *metric_events]}
    expected_stages = {
        "vocab.validate",
        "vocab.ingest",
        "vocab.extract.regex_rules",
        "vocab.extract.yake_ext",
        "vocab.aggregate",
        "vocab.relations",
        "vocab.score",
        "vocab.persist",
        "vocab.extraction_run",
        "vocab.run_end",
    }
    assert expected_stages.issubset(all_stages)
    for ev in [*app_events, *metric_events]:
        assert ev["schema_version"] == "1"
        assert ev["pipeline_run_id"] == "run_20261128_120000_beef"
        assert ev["vocab_run_id"] == run.run_id
        assert ev["obs_trace_id"] == "trace-1234"
        assert "quote" not in json.dumps(ev)


def test_fail_open_on_sink_errors(monkeypatch: Any, tmp_path: Path) -> None:
    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("sink down")

    monkeypatch.setattr("packages.common.providers.factory.get_telemetry_provider", _boom)
    monkeypatch.setattr("packages.common.providers.factory.get_audit_sink_provider", _boom)

    obs = VocabObservability(log_dir=tmp_path)
    ctx = ObsContext(vocab_run_id="vrun-fail-open", domain="escrow")
    with obs.stage(ctx, "vocab.aggregate") as st:
        st.counts = {"input": 1, "output": 1}

    record_metric_best_effort("vocab.stage.duration_ms", 10.0)
    emit_audit("semantic.vocab.promote", {"vocab_run_id": "vrun-fail-open"}, user_id="u1")


def test_discovery_id_propagation_and_promote_audit(
    monkeypatch: Any, tmp_path: Path
) -> None:
    arts = FileEakgArtifactStore(
        tmp_path / "eakg", registry_path=tmp_path / "eakg" / "registry.json"
    )
    arts.ensure_schema()
    arts.put_kv(
        "docs.crawl_manifest",
        {
            "pages": {
                "1001": {
                    "title": "Escrow Administration",
                    "path": "sop/1001.md",
                    "space": "ESCROW",
                }
            }
        },
    )
    arts.put_sop_page(
        "sop/1001.md",
        "# Escrow Administration\nEscrow Balance (EB) is maintained monthly for tax disbursements.\n",
    )

    audit_events: list[Any] = []

    class _FakeAuditSink:
        async def emit(self, event: Any) -> None:
            audit_events.append(event)

    monkeypatch.setattr(
        "packages.common.providers.factory.get_audit_sink_provider",
        lambda: _FakeAuditSink(),
    )

    res = asyncio.run(
        run_vocabulary_discovery(
            {
                "domain": "escrow",
                "_arts": arts,
                "_pipeline_run_id": "run_20261128_164000_cafe",
                "extractors": ["regex_rules"],
                "save_extraction_run": False,
            }
        )
    )
    assert res["status"] == "ok"
    assert res["pipeline_run_id"] == "run_20261128_164000_cafe"
    vrun_id = res["run_id"]

    # Verify VocabRunRecord persisted pipeline_run_id in default store and promote emits audit
    promo = promote_run_candidates(
        run_id=vrun_id,
        domain="escrow",
        arts=arts,
        obs_trace_id="trace-promote-1",
        actor_id="key-steward-1",
    )
    assert promo["status"] == "ok"
    assert len(audit_events) == 1
    ev = audit_events[0]
    assert ev.event_type == "semantic.vocab.promote"
    assert ev.user_id == "key-steward-1"
    assert ev.session_id == "trace-promote-1"
    assert ev.payload["vocab_run_id"] == vrun_id


def test_eval_service_emits_eval_stream_and_suppresses_info_spam(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    store = FileVocabStore(root=tmp_path / "vocab_store")
    arts = FileEakgArtifactStore(
        tmp_path / "eakg_store", registry_path=tmp_path / "eakg_store" / "registry.json"
    )
    obs = VocabObservability(log_dir=log_dir)
    orch = ExtractionOrchestrator(store=store, arts=arts, obs=obs)
    svc = EvaluationService(orch)

    payload = svc.run_five_way_benchmark(
        domain="escrow",
        gold_grades={"escrow balance": "term"},
        inline_texts=[
            {
                "doc_id": "doc-eval-1",
                "title": "Escrow",
                "text": "Escrow Balance (EB) is held for tax and insurance disbursements.",
            }
        ],
    )
    assert len(payload["results"]) == 5

    eval_events = _read_jsonl(log_dir / "vocab_eval.jsonl")
    bench_events = [e for e in eval_events if e.get("stage_id") == "vocab.eval.benchmark"]
    summary_events = [e for e in eval_events if e.get("stage_id") == "vocab.eval.summary"]
    assert len(bench_events) == 5
    assert len(summary_events) == 1
    assert summary_events[0]["eval_id"] == payload["eval_id"]

    app_events = _read_jsonl(log_dir / "vocab_app.jsonl")
    info_app = [e for e in app_events if e.get("level") == "INFO"]
    assert len(info_app) == 0
