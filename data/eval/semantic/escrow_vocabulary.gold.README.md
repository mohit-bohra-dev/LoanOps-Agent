# Escrow vocabulary gold set

**File:** `escrow_vocabulary.gold.jsonl`  
**Updated:** 2026-11-28 (post-M0 — expanded because original 5 labels were too thin for useful P@K)

## What “gold” means

Human answer key for eval. Each row:

| Field | Meaning |
|-------|---------|
| `label` | Preferred term spelling |
| `alt_labels` | Optional variants / acronyms counted as the same concept |
| `grade` | `term` (should be in CV) · `near-term` (acceptable / borderline) · `not` (known junk if listed) |
| `domain` | `escrow` |

Judged precision treats `term` + `near-term` as positives.

## How this list was built

1. Kept the original five pilot labels.
2. Added terms that appear as **SOP titles** or repeated domain phrases under
   `sop_page_cache/SC/escrow-management` (escrow surplus, IOE, IEAD, EFTA, etc.).
3. Added a few high-value extract hits that are clearly domain terms
   (`Escrow Shortage Paid`, `Negative Escrow Balance`) — **not** the whole
   extractor dump (that would cheat the metric).
4. Excluded boilerplate / process junk seen in extracts (`New`, `NOTE`,
   `employees`, `Approved By`, bare `Escrow` alone as too generic for this set —
   we prefer `Escrow Analysis` / `Escrow Account`).

This is still a **draft steward list**, not dual-annotated. Cohen’s κ stays N/A
until a second annotator grades the same labels.

## Split

`escrow_vocabulary.split.json` — re-frozen after expansion (seed 42 on
`grade ∈ {term, near-term}` primary labels).
