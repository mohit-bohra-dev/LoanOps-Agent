# M1a — Approval integrity (milestone report)

**Branch:** `milestone/1a-approval-integrity`  
**Date:** 2026-11-28  
**Depends on:** M0 baseline (`milestone/0-baseline`)

## What changed

- **Python guard** (`packages/eakg/proposal_integrity.py`): `append_proposal` rejects
  `status ∈ {approved, modified}` on both file and Postgres artifact stores.
- **Numbered SQL migrations** under `packages/eakg/sql/migrations/`:
  - `0001_schema_migrations.sql` — `eakg_schema_migrations` version table
  - `0002_proposal_status_integrity.sql` — BEFORE INSERT/UPDATE trigger on
    `eakg_proposals` raising on steward-only statuses
- **`ensure_schema`** (Postgres) applies base DDL then pending migrations
  (idempotent; dollar-quote-aware SQL splitter).
- **Audit helper** `audit_store_proposals` / `audit_forbidden_proposal_statuses`
  report legacy violating rows **without mutating them**.

Studio `ontology_review.decide(approve|modify)` unchanged: still appends
decision events; folded status becomes approved/modified. Proposal rows stay
`proposed`.

### Lifecycle naming (left as-is; non-breaking)

| Brief | Repo |
|-------|------|
| `in_review` | `under_review` (`claim`) |
| `merged_into(X)` | `status=merged` + `merge_into` |
| `pending_review` | legacy emit alias for `proposed` on ontology layer |

## How to run

```powershell
# Unit + file-store + decide path
uv run python -m pytest projects/LoanOps.Eakg/packages/eakg/tests/test_proposal_integrity.py -v

# Include DB trigger test (ephemeral Postgres example)
docker run -d --name loanops-m1a-pg -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=loanops_m1a -p 55432:5432 postgres:16-alpine
$env:VOCAB_M1A_PG_DSN = "postgresql://postgres:postgres@127.0.0.1:55432/loanops_m1a"
uv run python -m pytest projects/LoanOps.Eakg/packages/eakg/tests/test_proposal_integrity.py -v
```

Backfill check (report only):

```powershell
uv run python -c "
from packages.eakg.artifact_store import get_eakg_artifact_store
from packages.eakg.proposal_integrity import audit_store_proposals
s = get_eakg_artifact_store(); s.ensure_schema()
# pass known proposal repo ids for your domains
print(audit_store_proposals(s.read_proposals, ['semantic:vocabulary:escrow']))
"
```

## Test results

```
7 passed in 0.65s  (with VOCAB_M1A_PG_DSN against postgres:16-alpine)
+ test_artifact_store.py / test_decide_split_alt_label.py → 3 passed
```

- (a) Direct SQL INSERT of `status=approved` → trigger / CheckViolation  
- (b) `decide(..., approve)` → decision event + folded `approved`  
- (c) `store.append_proposal(..., status=approved)` → `ProposalIntegrityError`

Ruff: clean on new modules (`proposal_integrity.py`, tests). Pre-existing E501
in unrelated `artifact_store.py` SQL lines left untouched.  
mypy 2.1.0 hit an internal error on this environment when typechecking
`artifact_store.py`; `proposal_integrity.py` is fully typed — re-run mypy in CI.

## Limitations

- Guard is on **proposal payloads**, not a materialized `status` column (fold
  still computes approved from decide events). Intentional under D1.
- File backend has no SQL trigger — Python guard only (product path is Postgres).
- Legacy proposal rows with `approved`/`modified` are **reported**, not auto-fixed.
- Does not add char offsets (M1b).

## Proposed next step

**Review checkpoint** after M0+M1a: M0 shows 0 gold hits at 10 sections (1 hit at
50). Suggest confirming whether M1b+M4 (offsets + extractors) or expanding
baseline corpus/gold comes first before M2/M3.
