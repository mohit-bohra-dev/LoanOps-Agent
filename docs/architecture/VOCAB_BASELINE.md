# Vocabulary Baseline (M0)

**Run date (UTC):** 2026-11-28T15:00:15.183068+00:00  
**Git SHA:** `7a1e3c2305fd79975ff99ec480178929fc726e23`  
**Domain:** escrow  
**Authorized scope:** `max_sections=10` (user override; catalog default is 50).

Side note (not headline): a full catalog-default 50-section run also completed
(`extraction_run_id=20261128T145657Z-c67049`, ~51 min cold LLM). It scored 106
written / 150 extraction rows and hit **1** gold label (`escrow analysis`) →
strict P@50 = 0.02. The 10-section headline below hits **0** gold labels.

## How to reproduce

```powershell
uv run python scripts/vocab_baseline_eval.py --max-sections 10
```

Requires file artifact store at `data/pipeline_store` with `docs.crawl_manifest` + `sop_page_cache` (SC escrow pages).

## Config

| Param | Value |
|-------|-------|
| `domain` | `escrow` |
| `space_keys` | `['SC']` |
| `max_sections` | `10` |
| `queue_cap` | `200` |
| `scoring_version` | `termhood-v1` |
| `prompt_version` | `candidate-term-extraction-v3` |
| `few_shot_k` | `4` |
| `self_verify` | `True` |
| `emit_nesting_hints` | `False` |
| `enable_structured` | `False` |
| `similarity_threshold` | `0.82` |
| `force` | `True` |

## Gold set

- File: `data/eval/semantic/escrow_vocabulary.gold.jsonl` (6 graded keys)
- Grade inference: **missing grade field → term**
- Freeze: `data/eval/semantic/escrow_vocabulary.split.json` (seed=42)
  - train: escrow analysis, overage, shortage
  - test: annual analysis, unpaid principal balance
- Dual-annotator file: **none** → Cohen's κ **N/A**

## Candidate counts

- Sections processed: `10`
- Candidates scored: `29`
- Candidates written (queue): `29` (cap=200)
- By source: `{'structural': 25, 'llm': 10}`
- Extraction run: `20261128T150015Z-916bc9`

## Metrics (full gold)

| K | Judged P@K | Strict P@K | Recall@K |
|---|------------|------------|----------|
| 25 | 0.0000 | 0.0000 | 0.0000 |
| 50 | 0.0000 | 0.0000 | 0.0000 |
| 100 | 0.0000 | 0.0000 | 0.0000 |
| 200 | 0.0000 | 0.0000 | 0.0000 |

- Evidence validity: **1.0000**
- Quote-verification rate (LLM kept / kept+ungrounded-drop): **0.7692307692307693**
- Test-split (frozen) P@50 / R@50: `0.0` / `0.0` (n_test=2)

## LLM call counters

```json
{
  "llm_attempted": 0,
  "llm_failed": 0,
  "llm_cache_hit": 10,
  "llm_raw_items": 13,
  "llm_kept": 10,
  "llm_dropped_ungrounded": 3,
  "llm_verify_rejected": 0,
  "llm_label_generated": 0
}
```

Cost: not metered (local Ollama / configured provider). Chat/embedding providers come from packages.common.settings / get_chat_provider at runtime. This script does not pin model IDs in params; see discovery llm_* counters and extraction run meta.

## Where precision is lost

Heuristic buckets over top-200 scored candidates that are **not** gold positives (not steward judgments):

```json
{
  "other_unjudged": 28,
  "generic": 1,
  "boilerplate": 6
}
```

- Structural vs LLM yield: see `by_source` counts above (25 structural / 10 llm in extraction JSONL; 29 after signature dedupe into queue).
- **Zero gold hits at 10 sections** — loss is recall of gold terms (not in first 10 SOP sections), not false-positive ranking among gold. Expand sections or gold coverage before tuning thresholds.
- Gold is tiny (5 concepts + 1 alt) → strict P@K is dominated by unjudged mass; judged P@K only scores labels that appear in gold.
- Thresholds were **not** lowered for this report.

## Reproducibility

LLM + embedding NN can vary across cold runs. Re-run with warm LLM section cache (same prompt_version + section_hash) should match llm_kept/dropped and structural scores; cold LLM may differ. Structural extractors are deterministic for fixed SOP bodies.

## Provenance gaps (feed M10)

- Git SHA: captured.
- Config values: captured in this report.
- Model id / prompt **content** hash: **not** systematically on discovery report today (prompt_version string only).
- Per-call cost USD: **not** captured.
