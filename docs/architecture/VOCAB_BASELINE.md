# Vocabulary Baseline (M0)

**Run date (UTC):** 2026-11-28T15:13:08.189784+00:00  
**Git SHA:** `6e8cbea1672e24c671212442a25065495f56085a`  
**Domain:** escrow  
**Authorized scope:** `max_sections=10` (rescore of run `20261128T150015Z-916bc9`)

**Gold update (same day):** expanded from 5 → **35 primary labels** (45 keys with alts).
See `data/eval/semantic/escrow_vocabulary.gold.README.md`. Extraction logic unchanged —
only the answer key grew. 10-section run now hits 2 gold labels; 50-section side run hits 8.

## How to reproduce

```powershell
uv run python scripts/vocab_baseline_eval.py --max-sections 10
# rescore only:
uv run python scripts/vocab_baseline_eval.py --skip-run
```

Requires file artifact store at `data/pipeline_store` with `docs.crawl_manifest` + `sop_page_cache` (SC escrow pages).

## Config

| Param | Value |
|-------|-------|
| `domain` | `escrow` |
| `space_keys` | `['SC']` |
| `max_sections` | `10` (this rescore; discovery not re-run) |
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

- File: `data/eval/semantic/escrow_vocabulary.gold.jsonl` (45 graded keys; 35 primary)
- Grades: explicit `term` / `near-term` on each row (see README)
- Freeze: `data/eval/semantic/escrow_vocabulary.split.json` (seed=42, re-frozen after expand)
  - train: analysis statement, escrow account, escrow analysis, escrow refund, escrow removal, escrow shortage paid, escrow surplus, flood insurance, impound, insurance line, mass escrow analysis, mortgage insurance, out of cycle escrow analysis, overage monitoring, payoff escrow refund, positive escrow balance, respa, shortage spread, stop payment, tax line, unpaid principal balance
  - test: annual analysis, bulk disbursement, cushion, efta, escrow maintenance, hazard insurance, initial escrow disclosure, interest on escrow, lafa, negative escrow balance, overage, shortage, tax variance, voluntary insurance removal
- Dual-annotator file: **none** → Cohen's κ **N/A**

## Candidate counts

- Sections processed: `10` (from extraction run meta)
- Candidates in JSONL scored for metrics: `35` (25 structural + 10 llm rows)
- By source: `{'structural': 25, 'llm': 10}`
- Extraction run: `20261128T150015Z-916bc9`
- Gold hits in this run: `escrow shortage paid`, `lafa`

## Metrics (full gold)

| K | Judged P@K | Strict P@K | Recall@K |
|---|------------|------------|----------|
| 25 | 1.0000 | 0.0800 | 0.0444 |
| 50 | 1.0000 | 0.0571 | 0.0444 |
| 100 | 1.0000 | 0.0571 | 0.0444 |
| 200 | 1.0000 | 0.0571 | 0.0444 |

- Evidence validity: **1.0000**
- Quote-verification rate (LLM kept / kept+ungrounded-drop): **N/A**
- Test-split (frozen) P@50 / R@50: `1.0` / `0.07142857142857142` (n_test=14)

## LLM call counters

```json
{
  "llm_attempted": null,
  "llm_failed": null,
  "llm_cache_hit": null,
  "llm_raw_items": null,
  "llm_kept": null,
  "llm_dropped_ungrounded": null,
  "llm_verify_rejected": null,
  "llm_label_generated": null
}
```

Cost: not metered (local Ollama / configured provider). Chat/embedding providers come from packages.common.settings / get_chat_provider at runtime. This script does not pin model IDs in params; see discovery llm_* counters and extraction run meta.

## Where precision is lost

Heuristic buckets over top-200 scored candidates that are **not** gold positives (not steward judgments):

```json
{
  "other_unjudged": 26,
  "generic": 1,
  "boilerplate": 6
}
```

- Structural vs LLM yield: see `by_source` counts above.
- Gold is tiny (5 concepts) → strict P@K is dominated by unjudged mass; judged P@K only scores labels that appear in gold.
- Thresholds were **not** lowered for this report.

## Reproducibility

LLM + embedding NN can vary across cold runs. Re-run with warm LLM section cache (same prompt_version + section_hash) should match llm_kept/dropped and structural scores; cold LLM may differ. Structural extractors are deterministic for fixed SOP bodies.

## Provenance gaps (feed M10)

- Git SHA: captured.
- Config values: captured in this report.
- Model id / prompt **content** hash: **not** systematically on discovery report today (prompt_version string only).
- Per-call cost USD: **not** captured.
