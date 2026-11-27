# Vocabulary Multi-Source

Delta on the ADR-036 governed vocabulary layer: better candidate precision,
identifier-aware matching, source-family-agnostic evidence, code/API
corroboration, and missing review actions — **not** a second vocabulary
platform.

Parent: [SOP Semantic Foundation](../sop-semantic-foundation/README.md).

> This README is the front door for the spec. It absorbs the executive summary;
> there is no separate `SUMMARY.md`.

## Executive Summary

**Status**: Implemented (P1–P5) · **Version**: 0.1.0 · **Created**: 2026-11-26

Escrow pilot baselines (~0.057 vocab precision, ~0.415 duplicate rate) show the
existing `semantic_vocabulary` path needs ranking and faithfulness work before
multi-source intake. This spec takes only the net-new ideas from the enterprise
ATE write-up and from Tran et al. (ACM CSUR 2026, doi:10.1145/3787584), and
implements them on top of modules that already ship.

### What Gets Implemented

- **P1 Precision** — C-value / DF / contrastive weirdness, queue cap, few-shot +
  self-verify LLM extract, label-in-quote faithfulness, nested-term hints,
  report-only precision@K
- **P2 Normalization + provenance** — camel/snake split in `normalize_label`,
  signature migration, extraction metadata, prompt-versioned LLM cache
- **P3 Evidence locator** — `{source_type, source_id, version, locator}`, stale
  marking, distinct-source resurface
- **P4 Structured corroboration** — Roslyn/OpenAPI → hiddenLabels + evidence by
  default; standalone candidates only via score + cap
- **P5 Review actions** — `split`, explicit alt-label attach; pgvector NN dedup
  suggestions (never auto-merge)

### Deferred

- **P6** JIRA / DB / spreadsheets — needs providers, CredentialBroker, PII
  redaction, local-model routing for restricted sources
- **P7** Supervised termhood classifier — after ~500 steward decisions + dep
  approval

### Core Approach

Extend `projects/LoanOps.Eakg/packages/eakg/semantic/` and the existing
Knowledge Studio `CandidatePanel`. Pipeline params only — no new env vars.
Vectors stay pgvector (ADR-034). No Qdrant, no `packages/vocabulary/` tree, no
new CLI, no spaCy by default.

### Approvals needed

| Item | Why |
|------|-----|
| ADR-036 amendment (or `decisions.md` entry) | Evidence locator shape + signature migration |
| Confirm no new env vars | Pipeline params only |
| FR-017 domain assignment rule | Blocks P4 domain wiring |
| spaCy | **Not** requested; pure-Python termhood default |
| P6 providers / PII / local-model policy | Before any JIRA/DB/sheet adapter |
| P7 ML dependency | Before supervised termhood classifier |

### Explicitly out

Second KG/vocab platform; new Studio workspace; auto-approve/merge; fine-tuned
token taggers; synthetic ATE corpora; RAKE/YAKE as primary generators; Qdrant;
ACTER scores as LoanOps gates.

## Documents

- [User Stories](./vocabulary-multi-source.story.md) — WHAT/WHY (FR/NFR/SC)
- [Technical Specification](./vocabulary-multi-source.spec.md) — HOW
- [Implementation Plan](./vocabulary-multi-source.plan.md) — Cursor todos P1–P5

## Gate (when executed)

Report-only first: precision@50 lift vs pilot baseline, evidence-validity ≥95%
on sample, dual-annotator κ measured, zero orphaned decisions after signature
migration spot-check, split/alt-label usable in CandidatePanel. Existing eval
thresholds unchanged.
