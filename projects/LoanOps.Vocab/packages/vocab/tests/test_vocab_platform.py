"""Tests for LLM-free deterministic extractors, shared processing, and orchestrator."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.vocab.config_schema import CommonRunConfig, RegexRulesConfig, RunRequestConfig
from packages.vocab.discovery import run_vocabulary_discovery
from packages.vocab.eval_metrics import (
    Grade,
    cohen_kappa,
    evidence_validity,
    exact_prf1,
    partial_token_jaccard_prf1,
    precision_at_k,
    strict_precision_at_k,
    vocab_eval_report,
)
from packages.vocab.evaluation import EvaluationService
from packages.vocab.ingest import DocumentIngestionService
from packages.vocab.models import VocabCandidateRecord
from packages.vocab.orchestrator import ExtractionOrchestrator
from packages.vocab.processing.normalizer import normalize_term, split_identifier
from packages.vocab.processing.relations import (
    annotate_relation_hints,
    has_numeric_mismatch,
)
from packages.vocab.store import FileVocabStore
from packages.vocab.termhood import CorpusStats, apply_queue_cap, nesting_pairs, score_candidates

SAMPLE_SOP = """# Escrow Account Management
Escrow Shortage: Occurs when the projected minimum balance falls below the required cushion.
The **Escrow Analysis** must comply with Real Estate Settlement Procedures Act (RESPA).
Review Form 1098 and Form 1099 filings before updating `escrowBalance` or `loan_status`.
Escrow Shortage occurs during annual Escrow Analysis and Escrow Shortage remediation.
"""


def test_split_identifier_and_normalize() -> None:
    assert split_identifier("escrowBalance") == "escrow Balance"
    assert split_identifier("loan_status") == "loan status"
    norm, lemma = normalize_term("Escrow Shortages")
    assert norm == "escrow shortages"
    assert lemma == "escrow shortage"


def test_numeric_code_guard_prevents_false_merge() -> None:
    assert has_numeric_mismatch("Form 1098", "Form 1099") is True
    assert has_numeric_mismatch("Escrow Shortage", "Escrow Shortages") is False

    c1 = VocabCandidateRecord(
        candidate_id="c1",
        signature="s1",
        domain="escrow",
        label="Form 1098",
        pref_label="Form 1098",
        normalized_label="form 1098",
    )
    c2 = VocabCandidateRecord(
        candidate_id="c2",
        signature="s2",
        domain="escrow",
        label="Form 1099",
        pref_label="Form 1099",
        normalized_label="form 1099",
    )
    hints = annotate_relation_hints([c1, c2], threshold=0.7)
    assert hints == 0
    assert c1.duplicate_of_suggestions == []


def test_regex_redos_validation() -> None:
    with pytest.raises(ValueError, match="ReDoS"):
        RegexRulesConfig(custom_patterns=[r"(a+)+b"])


def test_multi_source_ingest_offsets() -> None:
    svc = DocumentIngestionService()
    md_segs = svc.ingest_markdown("sop-1", SAMPLE_SOP)
    assert len(md_segs) >= 1
    assert "Escrow Shortage" in md_segs[0].text
    assert md_segs[0].end_char > md_segs[0].start_char

    ddl = "CREATE TABLE escrow_accounts (id INT PRIMARY KEY, shortage_amount DECIMAL);"
    ddl_segs = svc.ingest_sql_ddl("schema-1", ddl)
    assert len(ddl_segs) == 1
    assert ddl_segs[0].locator["table"] == "escrow_accounts"

    openapi = json.dumps(
        {
            "paths": {
                "/escrow": {
                    "get": {
                        "operationId": "getEscrowBalance",
                        "summary": "Retrieve escrow balance",
                    }
                }
            },
            "components": {
                "schemas": {
                    "ShortageStatus": {
                        "type": "string",
                        "enum": ["Open", "Cured"],
                    }
                }
            },
        }
    )
    api_segs = svc.ingest_openapi("api-1", openapi)
    assert len(api_segs) == 2


def test_orchestrator_dynamic_selection_presets_and_compare(tmp_path: Path) -> None:
    vstore = FileVocabStore(root=tmp_path / "vocab_store")
    orch = ExtractionOrchestrator(store=vstore)

    req1 = RunRequestConfig(
        selected_extractors=["regex_rules", "rake_ext"],
        common_config=CommonRunConfig(
            domain="escrow",
            source_types=["inline_text"],
            save_extraction_run=True,
        ),
        inline_texts=[{"doc_id": "doc1", "title": "Escrow SOP", "text": SAMPLE_SOP}],
    )
    run1, cands1 = orch.execute_run(req1, runs_root=tmp_path / "runs")
    assert run1.status == "completed"
    assert len(cands1) > 0
    assert all(
        set(c.extractors) <= {"regex_rules", "rake_ext"} for c in cands1
    )
    # Verify verbatim evidence
    assert all(c.evidence and c.evidence[0].quote for c in cands1)

    # Dynamic per-extractor JSONL written
    run_dir = tmp_path / "runs" / "escrow" / run1.run_id
    assert (run_dir / "regex_rules.jsonl").is_file()
    assert (run_dir / "rake_ext.jsonl").is_file()
    assert (run_dir / "candidates.jsonl").is_file()
    assert not (run_dir / "llm.jsonl").exists()

    # Second run with additional extractors + compare
    req2 = RunRequestConfig(
        selected_extractors=["regex_rules", "cvalue", "yake_ext", "textrank_ext"],
        common_config=CommonRunConfig(
            domain="escrow",
            source_types=["inline_text"],
            save_extraction_run=False,
        ),
        extractor_configs={"cvalue": {"min_freq": 1}},
        inline_texts=[{"doc_id": "doc1", "title": "Escrow SOP", "text": SAMPLE_SOP}],
    )
    run2, _ = orch.execute_run(req2)
    assert run2.status == "completed"

    diff = orch.compare_runs(run1.run_id, run2.run_id)
    assert 0.0 <= diff["jaccard_overlap"] <= 1.0

    # Export formats
    csv_text, csv_ct = orch.export_candidates(run1.run_id, fmt="csv")
    assert csv_ct == "text/csv"
    assert "pref_label" in csv_text

    ttl_text, ttl_ct = orch.export_candidates(run1.run_id, fmt="skos_ttl")
    assert ttl_ct == "text/turtle"
    assert "skos:Concept" in ttl_text

    # Presets
    preset = orch.save_preset(
        name="Escrow Default",
        description="Regex + RAKE",
        selected_extractors=["regex_rules", "rake_ext"],
        common_config=req1.common_config.model_dump(),
        extractor_configs={},
    )
    assert vstore.get_preset(preset.preset_id) is not None


def test_five_way_golden_evaluation(tmp_path: Path) -> None:
    vstore = FileVocabStore(root=tmp_path / "vocab_store")
    orch = ExtractionOrchestrator(store=vstore)
    svc = EvaluationService(orch)
    report = svc.run_five_way_benchmark(
        domain="escrow",
        gold_grades={
            "escrow shortage": "term",
            "escrow analysis": "term",
            "escrow account management": "term",
        },
        inline_texts=[{"doc_id": "doc1", "title": "Escrow SOP", "text": SAMPLE_SOP}],
        source_types=["inline_text"],
    )
    assert len(report["results"]) == 5
    assert report["best_benchmark"]


def test_termhood_and_eval_metrics() -> None:
    stats = CorpusStats()
    stats.add_document(SAMPLE_SOP, in_domain=True)
    cands: list[dict[str, Any]] = [
        {"label": "Escrow Shortage", "normalized_label": "escrow shortage", "evidence": [{"source_type": "sop_page"}]},
        {"label": "Escrow", "normalized_label": "escrow", "evidence": [{"source_type": "sop_page"}]},
    ]
    score_candidates(cands, corpus_stats=stats)
    assert float(cands[0]["composite_score"]) > 0.0
    assert "nc_value" in cands[0]["signals"]
    assert len(apply_queue_cap(cands, queue_cap=1)) == 1
    assert nesting_pairs(cands) == [("escrow shortage", "escrow")]

    gold: dict[str, Grade] = {"escrow shortage": "term", "escrow": "near-term", "noise": "not"}
    assert precision_at_k(["escrow shortage", "noise"], gold, k=2) == 0.5
    assert strict_precision_at_k(["escrow shortage", "unknown"], gold, k=2) == 0.5
    assert exact_prf1(["escrow shortage"], {"escrow shortage"})["f1"] == 1.0
    assert partial_token_jaccard_prf1(["escrow shortage"], {"escrow shortage"})["f1"] == 1.0
    assert evidence_validity([{"evidence": [{"quote": "Escrow Shortage"}]}]) == 1.0
    assert cohen_kappa(["term", "not"], ["term", "not"]) == 1.0
    rep = vocab_eval_report(cands, gold)
    assert rep["report_only"] is True


@pytest.mark.asyncio
async def test_discovery_bridge_llm_free(tmp_path: Path) -> None:
    arts = FileEakgArtifactStore(tmp_path / "eakg_store", registry_path=tmp_path / "reg.yaml")
    arts.ensure_schema()
    arts.put_sop_page("escrow/sop.md", SAMPLE_SOP)
    arts.put_kv(
        "docs.crawl_manifest",
        {"pages": {"escrow-1": {"space_key": "ESC", "path": "escrow/sop.md"}}},
    )
    res = await run_vocabulary_discovery({"domain": "escrow", "_arts": arts})
    assert res["status"] == "ok"
    assert res["candidates_written"] > 0
    proposals = arts.read_proposals("semantic:vocabulary:escrow")
    assert len(proposals) > 0
    assert all(p["status"] == "proposed" for p in proposals)


def test_cancel_event_stops_extractor(tmp_path: Path) -> None:
    vstore = FileVocabStore(root=tmp_path / "vocab_store")
    orch = ExtractionOrchestrator(store=vstore)
    ev = threading.Event()
    ev.set()
    plugin = orch.registry.get("regex_rules")
    assert plugin is not None
    segs = orch.ingest_svc.ingest_markdown("d1", SAMPLE_SOP)
    assert plugin.extract(segs, {}, cancel_event=ev) == []
