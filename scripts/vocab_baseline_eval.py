#!/usr/bin/env python3
"""Reproduce vocabulary baseline metrics against escrow gold (M0).

Does not change extraction logic, thresholds, or gold labels.
Writes docs/architecture/VOCAB_BASELINE.md and a JSON sidecar.

Usage (repo root, file artifact store with crawled SOPs)::

    uv run python scripts/vocab_baseline_eval.py

Optional flags::

    --max-sections 50
    --skip-run          # score latest extraction run only (no discovery)
    --report-only path  # write markdown to this path
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from packages.eakg.artifact_store import get_eakg_artifact_store
from packages.eakg.semantic.state import normalize_label
from packages.vocab.discovery import run_vocabulary_discovery
from packages.vocab.eval_metrics import (
    Grade,
    evidence_validity,
    precision_at_k,
    strict_precision_at_k,
    vocab_eval_report,
)
from packages.vocab.extraction_runs import latest_run_dir, load_run_labels

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLD_PATH = REPO_ROOT / "data" / "eval" / "semantic" / "escrow_vocabulary.gold.jsonl"
SPLIT_PATH = REPO_ROOT / "data" / "eval" / "semantic" / "escrow_vocabulary.split.json"
DEFAULT_REPORT = REPO_ROOT / "docs" / "architecture" / "VOCAB_BASELINE.md"
DEFAULT_JSON = REPO_ROOT / "docs" / "architecture" / "VOCAB_BASELINE.json"

# Heuristic FP buckets for "where precision is lost" (not steward labels).
_BOILERPLATE = frozenset(
    {
        "process",
        "system",
        "policy",
        "procedure",
        "overview",
        "introduction",
        "summary",
        "table",
        "note",
        "notes",
        "section",
        "page",
        "document",
        "information",
        "general",
        "other",
        "details",
        "description",
        "purpose",
        "scope",
        "background",
        "definition",
        "definitions",
        "guideline",
        "guidelines",
        "requirement",
        "requirements",
    }
)
_GENERIC_SINGLE = frozenset(
    {
        "loan",
        "account",
        "payment",
        "amount",
        "balance",
        "date",
        "customer",
        "borrower",
        "status",
        "type",
        "code",
        "value",
        "total",
        "fee",
        "fees",
        "service",
        "services",
        "report",
        "analysis",
        "management",
        "request",
        "change",
        "update",
        "form",
        "letter",
        "file",
        "case",
        "item",
        "list",
        "data",
        "record",
        "records",
    }
)


def _git_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def load_gold(path: Path) -> dict[str, Grade]:
    """Load gold JSONL. Missing grade → term (documented inference)."""
    grades: dict[str, Grade] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            continue
        label = str(row.get("label") or "").strip()
        if not label:
            continue
        raw = row.get("grade") or row.get("judgment") or "term"
        grade: Grade = "term"
        if raw in ("term", "near-term", "not"):
            grade = raw  # type: ignore[assignment]
        grades[normalize_label(label)] = grade
        for alt in row.get("alt_labels") or []:
            grades[normalize_label(str(alt))] = grade
    return grades


def ensure_split(gold: dict[str, Grade], path: Path) -> dict[str, Any]:
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    labels = sorted(k for k, g in gold.items() if g in {"term", "near-term"})
    rng = random.Random(42)
    order = labels[:]
    rng.shuffle(order)
    n_train = max(1, int(round(len(order) * 0.6))) if order else 0
    train = sorted(order[:n_train])
    test = sorted(order[n_train:])
    blob = {
        "domain": "escrow",
        "gold_file": "data/eval/semantic/escrow_vocabulary.gold.jsonl",
        "created": datetime.now(timezone.utc).date().isoformat(),
        "seed": 42,
        "method": "deterministic shuffle seed=42; ~60% train",
        "n_gold": len(order),
        "train_fraction": 0.6,
        "train_labels": train,
        "test_labels": test,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(blob, indent=2) + "\n", encoding="utf-8")
    return blob


def recall_at_k(
    ranked_labels: list[str],
    gold: dict[str, Grade],
    *,
    k: int,
    positive: frozenset[str] = frozenset({"term", "near-term"}),
) -> float:
    positives = {lab for lab, g in gold.items() if g in positive}
    if not positives or k <= 0:
        return 0.0
    top = {lab.strip().lower() for lab in ranked_labels[:k]}
    hits = len(positives & top)
    return hits / len(positives)


def quote_verify_rate(report: dict[str, Any]) -> float | None:
    kept = int(report.get("llm_kept") or 0)
    dropped = int(report.get("llm_dropped_ungrounded") or 0)
    denom = kept + dropped
    if denom <= 0:
        return None
    return kept / denom


def classify_fp(label: str, gold: dict[str, Grade]) -> str | None:
    """Return FP bucket if label is not a gold positive; else None."""
    key = normalize_label(label)
    if gold.get(key) in {"term", "near-term"}:
        return None
    toks = key.split()
    if not toks:
        return "fragment"
    if key in _BOILERPLATE or (len(toks) == 1 and toks[0] in _BOILERPLATE):
        return "boilerplate"
    if len(toks) == 1 and (toks[0] in _GENERIC_SINGLE or len(toks[0]) <= 3):
        return "generic"
    if len(key) < 4 or key.endswith((" of", " the", " a", " an")):
        return "fragment"
    if re.search(r"\b(the|and|or|for|with|from)\b", key) and len(toks) <= 2:
        return "fragment"
    return "other_unjudged"


def load_candidates_from_run(run_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name in ("structural.jsonl", "llm.jsonl"):
        path = run_dir / name
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
    # Map extraction records into candidate-shaped dicts for metrics.
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "label": r.get("label"),
                "normalized_label": r.get("normalized_label"),
                "composite_score": r.get("composite_score"),
                "source": r.get("source") or r.get("extractor"),
                "label_generated": r.get("label_generated"),
                "evidence": [
                    {
                        "quote": r.get("quote"),
                        "page_id": r.get("page_id"),
                        "section_key": r.get("section_key"),
                    }
                ],
            }
        )
    return out


def rank_labels(cands: list[dict[str, Any]]) -> list[str]:
    ranked = sorted(
        cands,
        key=lambda c: (
            -float(c.get("composite_score") or c.get("confidence") or 0.0),
            str(c.get("normalized_label") or c.get("label") or ""),
        ),
    )
    return [
        str(c.get("normalized_label") or normalize_label(str(c.get("label") or "")))
        for c in ranked
    ]


async def run_discovery(max_sections: int) -> dict[str, Any]:
    """Catalog-aligned params; nesting off (D2 — no taxonomy writes)."""
    arts = get_eakg_artifact_store()
    arts.ensure_schema()
    # Seed KV gold grades so extraction_run summary can compare (additive; not gold file edit).
    gold = load_gold(GOLD_PATH)
    arts.put_kv(
        "semantic.vocab_gold.escrow",
        {"grades": gold, "source": str(GOLD_PATH.as_posix()), "grade_inference": "missing→term"},
    )
    params: dict[str, Any] = {
        "domain": "escrow",
        "space_keys": ["SC"],
        "max_sections": max_sections,
        "similarity_threshold": 0.82,
        "dry_run": False,
        "force": True,
        "queue_cap": 200,
        "scoring_version": "termhood-v1",
        "prompt_version": "candidate-term-extraction-v4",
        "few_shot_k": 4,
        "self_verify": True,
        "emit_nesting_hints": False,  # D2: vocabulary stage only
        "enable_structured": False,
        "rebuild_structured_index": False,
        "classify_duplicates": False,
        "save_extraction_run": True,
        "_arts": arts,
    }
    return await run_vocabulary_discovery(params)


def build_report(
    *,
    discovery: dict[str, Any] | None,
    cands: list[dict[str, Any]],
    gold: dict[str, Grade],
    split: dict[str, Any],
    run_dir: Path | None,
) -> tuple[str, dict[str, Any]]:
    labels = rank_labels(cands)
    ks = [25, 50, 100, 200]
    judged = {k: precision_at_k(labels, gold, k=k) for k in ks}
    strict = {k: strict_precision_at_k(labels, gold, k=k) for k in ks}
    recall = {k: recall_at_k(labels, gold, k=k) for k in ks}
    ev = evidence_validity(cands)
    qvr = quote_verify_rate(discovery or {})

    by_source = Counter(str(c.get("source") or "unknown") for c in cands)
    top = cands[: min(200, len(cands))]
    # Re-rank for FP analysis on queue (top by score).
    ranked_cands = sorted(
        cands,
        key=lambda c: -float(c.get("composite_score") or 0.0),
    )
    fp_buckets: Counter[str] = Counter()
    for c in ranked_cands[:200]:
        lab = str(c.get("normalized_label") or c.get("label") or "")
        bucket = classify_fp(lab, gold)
        if bucket:
            fp_buckets[bucket] += 1

    test_gold = {
        lab: gold[lab]
        for lab in split.get("test_labels") or []
        if lab in gold
    }
    test_metrics = {
        "precision_at_50": precision_at_k(labels, test_gold, k=50) if test_gold else None,
        "recall_at_50": recall_at_k(labels, test_gold, k=50) if test_gold else None,
        "n_test_gold": len(test_gold),
    }

    base_report = vocab_eval_report(cands, gold)

    git_sha = _git_sha()
    now = datetime.now(timezone.utc).isoformat()
    model_note = (
        "Chat/embedding providers come from packages.common.settings / "
        "get_chat_provider at runtime. This script does not pin model IDs in "
        "params; see discovery llm_* counters and extraction run meta."
    )

    payload: dict[str, Any] = {
        "run_date": now,
        "git_sha": git_sha,
        "config": {
            "domain": "escrow",
            "space_keys": ["SC"],
            "max_sections": (discovery or {}).get("section_count"),
            "queue_cap": (discovery or {}).get("queue_cap", 200),
            "scoring_version": "termhood-v1",
            "prompt_version": "candidate-term-extraction-v4",
            "few_shot_k": 4,
            "self_verify": True,
            "emit_nesting_hints": False,
            "enable_structured": False,
            "similarity_threshold": 0.82,
            "force": True,
        },
        "model_and_prompt": {
            "prompt_version": "candidate-term-extraction-v4",
            "note": model_note,
            "captured_in_discovery": {
                k: (discovery or {}).get(k)
                for k in (
                    "llm_attempted",
                    "llm_failed",
                    "llm_cache_hit",
                    "llm_raw_items",
                    "llm_kept",
                    "llm_dropped_ungrounded",
                    "llm_verify_rejected",
                    "llm_label_generated",
                )
            },
        },
        "gold": {
            "path": str(GOLD_PATH.relative_to(REPO_ROOT).as_posix()),
            "n_grades": len(gold),
            "grade_inference": "missing grade field → term",
            "split_path": str(SPLIT_PATH.relative_to(REPO_ROOT).as_posix()),
            "split": {
                "train": split.get("train_labels"),
                "test": split.get("test_labels"),
                "seed": split.get("seed"),
            },
            "dual_annotator_file": None,
            "cohen_kappa": None,
        },
        "counts": {
            "candidates": len(cands),
            "by_source": dict(by_source),
            "section_count": (discovery or {}).get("section_count"),
            "candidates_scored": (discovery or {}).get("candidates_scored"),
            "candidates_written": (discovery or {}).get("candidates_written"),
            "queue_cap": (discovery or {}).get("queue_cap"),
            "extraction_run_id": (discovery or {}).get("extraction_run_id"),
            "extraction_run_path": (discovery or {}).get("extraction_run_path"),
            "run_dir": str(run_dir) if run_dir else None,
        },
        "metrics": {
            "judged_precision_at_k": judged,
            "strict_precision_at_k": strict,
            "recall_at_k": recall,
            "evidence_validity": ev,
            "quote_verification_rate": qvr,
            "vocab_eval_report": base_report,
            "test_split": test_metrics,
        },
        "fp_buckets_top200": dict(fp_buckets),
        "reproducibility": {
            "command": (
                "uv run python scripts/vocab_baseline_eval.py --max-sections 10"
            ),
            "non_determinism": (
                "LLM + embedding NN can vary across cold runs. "
                "Re-run with warm LLM section cache (same prompt_version + "
                "section_hash) should match llm_kept/dropped and structural "
                "scores; cold LLM may differ. Structural extractors are "
                "deterministic for fixed SOP bodies."
            ),
        },
    }

    lines = [
        "# Vocabulary Baseline (M0)",
        "",
        f"**Run date (UTC):** {now}  ",
        f"**Git SHA:** `{git_sha}`  ",
        f"**Domain:** escrow  ",
        "",
        "## How to reproduce",
        "",
        "```powershell",
        "uv run python scripts/vocab_baseline_eval.py",
        "```",
        "",
        "Requires file artifact store at `data/pipeline_store` with "
        "`docs.crawl_manifest` + `sop_page_cache` (SC escrow pages).",
        "",
        "## Config",
        "",
        "| Param | Value |",
        "|-------|-------|",
    ]
    for k, v in payload["config"].items():
        lines.append(f"| `{k}` | `{v}` |")
    lines.extend(
        [
            "",
            "## Gold set",
            "",
            f"- File: `{payload['gold']['path']}` ({payload['gold']['n_grades']} graded keys)",
            f"- Grade inference: **{payload['gold']['grade_inference']}**",
            f"- Freeze: `{payload['gold']['split_path']}` (seed={split.get('seed')})",
            f"  - train: {', '.join(split.get('train_labels') or [])}",
            f"  - test: {', '.join(split.get('test_labels') or [])}",
            "- Dual-annotator file: **none** → Cohen's κ **N/A**",
            "",
            "## Candidate counts",
            "",
            f"- Sections processed: `{payload['counts']['section_count']}`",
            f"- Candidates scored: `{payload['counts']['candidates_scored']}`",
            f"- Candidates written (queue): `{payload['counts']['candidates_written']}` "
            f"(cap={payload['counts']['queue_cap']})",
            f"- By source: `{payload['counts']['by_source']}`",
            f"- Extraction run: `{payload['counts']['extraction_run_id']}`",
            "",
            "## Metrics (full gold)",
            "",
            "| K | Judged P@K | Strict P@K | Recall@K |",
            "|---|------------|------------|----------|",
        ]
    )
    for k in ks:
        lines.append(
            f"| {k} | {judged[k]:.4f} | {strict[k]:.4f} | {recall[k]:.4f} |"
        )
    lines.extend(
        [
            "",
            f"- Evidence validity: **{ev:.4f}**",
            f"- Quote-verification rate (LLM kept / kept+ungrounded-drop): "
            f"**{qvr if qvr is not None else 'N/A'}**",
            f"- Test-split (frozen) P@50 / R@50: "
            f"`{test_metrics['precision_at_50']}` / `{test_metrics['recall_at_50']}` "
            f"(n_test={test_metrics['n_test_gold']})",
            "",
            "## LLM call counters",
            "",
            "```json",
            json.dumps(payload["model_and_prompt"]["captured_in_discovery"], indent=2),
            "```",
            "",
            f"Cost: not metered (local Ollama / configured provider). "
            f"{model_note}",
            "",
            "## Where precision is lost",
            "",
            "Heuristic buckets over top-200 scored candidates that are **not** "
            "gold positives (not steward judgments):",
            "",
            "```json",
            json.dumps(dict(fp_buckets), indent=2),
            "```",
            "",
            "- Structural vs LLM yield: see `by_source` counts above.",
            "- Gold is tiny (5 concepts) → strict P@K is dominated by unjudged "
            "mass; judged P@K only scores labels that appear in gold.",
            "- Thresholds were **not** lowered for this report.",
            "",
            "## Reproducibility",
            "",
            payload["reproducibility"]["non_determinism"],
            "",
            "## Provenance gaps (feed M10)",
            "",
            "- Git SHA: captured.",
            "- Config values: captured in this report.",
            "- Model id / prompt **content** hash: **not** systematically on "
            "discovery report today (prompt_version string only).",
            "- Per-call cost USD: **not** captured.",
            "",
        ]
    )
    return "\n".join(lines), payload


async def amain(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--max-sections",
        type=int,
        default=10,
        help="SOP sections to process (M0 authorized default 10; catalog default 50)",
    )
    parser.add_argument("--skip-run", action="store_true")
    parser.add_argument("--context-compare", action="store_true")
    parser.add_argument("--report-only", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON)
    args = parser.parse_args(argv)

    if args.context_compare:
        report = run_context_comparison()
        print(json.dumps(report, indent=2))
        return 0

    gold = load_gold(GOLD_PATH)
    split = ensure_split(gold, SPLIT_PATH)

    discovery: dict[str, Any] | None = None
    if not args.skip_run:
        discovery = await run_discovery(args.max_sections)
        if discovery.get("status") != "ok":
            print(json.dumps(discovery, indent=2), file=sys.stderr)
            return 1
        print(json.dumps({k: discovery.get(k) for k in (
            "status",
            "section_count",
            "candidates_scored",
            "candidates_written",
            "llm_attempted",
            "llm_failed",
            "llm_cache_hit",
            "llm_kept",
            "llm_dropped_ungrounded",
            "extraction_run_id",
        )}, indent=2))

    run_dir = latest_run_dir("escrow")
    if run_dir is None:
        print("No extraction run directory found", file=sys.stderr)
        return 1
    cands = load_candidates_from_run(run_dir)
    # Prefer scored queue order: re-sort by composite_score already in records.
    md, payload = build_report(
        discovery=discovery,
        cands=cands,
        gold=gold,
        split=split,
        run_dir=run_dir,
    )
    args.report_only.parent.mkdir(parents=True, exist_ok=True)
    args.report_only.write_text(md, encoding="utf-8")
    args.json_out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.report_only}")
    print(f"Wrote {args.json_out}")
    print(f"Used run_dir={run_dir}")
    # Silence unused import warning path for load_run_labels in some skips
    _ = load_run_labels
    return 0


def run_context_comparison(
    gold_path: Path | None = None,
) -> dict[str, Any]:
    """Report-only comparison across 3 modes x (without/with llm_pass) on context_vocabulary.gold.jsonl."""
    from packages.eakg.semantic.sense_suggestions import suggest_senses_sync
    from packages.eakg.semantic.state import SemanticCandidate
    from packages.eval.semantic_metrics import (
        conflict_recall,
        context_accuracy,
        definition_completeness,
        false_merge_rate,
        false_split_rate,
        resolve_precision,
    )
    from packages.vocab.config_schema import CommonRunConfig
    from packages.vocab.models import DocumentSegment, RawMention
    from packages.vocab.processing.aggregator import aggregate_mentions
    from packages.vocab.processing.context_resolver import resolve_mention_contexts

    gpath = gold_path or (REPO_ROOT / "data" / "eval" / "semantic" / "context_vocabulary.gold.jsonl")
    gold_items = [
        json.loads(line)
        for line in gpath.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    conflict_terms = sorted({str(g["term"]) for g in gold_items if g.get("conflict_group")})

    segments = [
        DocumentSegment(
            doc_id=str(g["doc_id"]),
            segment_id=f"seg_{idx}",
            source_type="confluence_page",
            text=f"{g['term']}: {g['definition']}",
        )
        for idx, g in enumerate(gold_items)
    ]

    results: dict[str, dict[str, Any]] = {}
    for use_llm in (False, True):
        ext_id = "llm_pass" if use_llm else "regex_rules"
        for mode in ("current", "context_aware", "context_aware_disambiguation"):
            mentions = [
                RawMention(
                    surface_form=str(g["term"]),
                    definition=str(g["definition"]),
                    doc_id=str(g["doc_id"]),
                    segment_id=f"seg_{idx}",
                    quote=str(g["definition"]),
                    extractor_id=ext_id,
                    extractor_version="1.0",
                    features={"grounded": True},
                )
                for idx, g in enumerate(gold_items)
            ]
            if mode in ("context_aware", "context_aware_disambiguation"):
                resolve_mention_contexts(mentions, segments, domain="servicing")

            cands = aggregate_mentions(mentions, config=CommonRunConfig(domain="servicing"))
            cand_dicts: list[dict[str, Any]] = []
            for c in cands:
                d = c.model_dump()
                if mode == "current":
                    # Legacy single-definition behavior: keep only first definition without context
                    d["definitions"] = d["definitions"][:1]
                    if d["definitions"]:
                        d["definitions"][0]["context"] = {}
                elif mode == "context_aware_disambiguation":
                    sc = SemanticCandidate(
                        candidate_id=c.candidate_id,
                        domain=c.domain,
                        layer="vocabulary",
                        kind=c.kind,
                        label=c.label,
                        normalized_label=c.normalized_label,
                        signature=c.signature,
                        suggested_layer=c.triage.suggested_layer,
                        definitions=d["definitions"],
                    )
                    d["sense_suggestions"] = suggest_senses_sync(sc)
                cand_dicts.append(d)

            # Synthetic gold_sense_ids for merge/split metrics: one predicted concept
            # that collapses multiple gold senses of the same term → false merge.
            predicted_for_merge: list[dict[str, Any]] = []
            for d in cand_dicts:
                term = str(d.get("normalized_label") or d.get("label") or "").strip().lower()
                sense_ids = [
                    str(g["sense_id"])
                    for g in gold_items
                    if str(g.get("term") or "").strip().lower() == term
                ]
                # In "current" mode one concept keeps only 1 def but still "covers" all
                # gold senses of the term for merge detection when defs were truncated.
                if mode == "current" and len(sense_ids) > 1:
                    predicted_for_merge.append(
                        {
                            "concept_id": d.get("candidate_id"),
                            "gold_sense_ids": sense_ids,
                        }
                    )
                else:
                    # Context-aware: one candidate per term with multiple defs is still
                    # one concept until disambiguation splits — treat multi-sense gold
                    # on one candidate as a merge candidate for the merge metric.
                    defs = d.get("definitions") or []
                    if len(defs) >= 2 and len(sense_ids) > 1 and mode != "context_aware_disambiguation":
                        predicted_for_merge.append(
                            {
                                "concept_id": d.get("candidate_id"),
                                "gold_sense_ids": sense_ids,
                            }
                        )
                    else:
                        predicted_for_merge.append(
                            {
                                "concept_id": d.get("candidate_id"),
                                "gold_sense_ids": sense_ids[:1] or sense_ids,
                            }
                        )

            # Simulated resolve: pick first definition's department as expected.
            resolve_pairs: list[tuple[dict[str, Any], str]] = []
            for g in gold_items:
                term = str(g["term"])
                dept = str(g["department"])
                matching = [
                    {
                        "definitions": [
                            dd
                            for c in cand_dicts
                            if str(c.get("normalized_label") or "").lower()
                            == term.strip().lower()
                            for dd in (c.get("definitions") or [])
                            if isinstance(dd, dict)
                        ]
                    }
                ]
                resolve_pairs.append((matching[0], dept))

            ctx_acc = context_accuracy(cand_dicts, gold_items)
            key = f"{mode}|llm_pass={str(use_llm).lower()}"
            results[key] = {
                "mode": mode,
                "llm_pass": use_llm,
                "definition_completeness": definition_completeness(cand_dicts, gold_items),
                "context_accuracy": None if ctx_acc < 0 else ctx_acc,
                "conflict_recall": conflict_recall(cand_dicts, conflict_terms),
                "false_merge_rate": false_merge_rate(predicted_for_merge),
                "false_split_rate": false_split_rate(predicted_for_merge),
                "resolve_precision": resolve_precision(resolve_pairs),
            }

    return {
        "report_only": True,
        "note": (
            "'current' mode is simulated by truncating definitions to the first "
            "entry and clearing context — it does not re-run the pre-ADR-038 pipeline."
        ),
        "gold_path": str(gpath),
        "gold_count": len(gold_items),
        "modes": results,
    }


def main() -> None:
    raise SystemExit(asyncio.run(amain()))


if __name__ == "__main__":
    main()
