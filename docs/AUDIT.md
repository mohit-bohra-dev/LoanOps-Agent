# Controlled Vocabulary Extraction Pipeline — STEP 0 Audit

**Status**: Read-only assessment (this file is the only deliverable of STEP 0)  
**Date**: 2026-11-28  
**Repo**: `LoanOps-Agent`  
**Scope**: Map existing ADR-036 / vocabulary-multi-source work against the Non-Negotiable Design Rules and target milestones M1–M10 in the STEP 0 brief.

**Prior art (do not reinvent):**

- `.ai/specs/vocabulary-multi-source/` — P1–P5 implemented; P6/P7 deferred  
- `docs/architecture/VOCAB_PIPELINE_ARCHITECTURE_REVIEW.md`  
- `docs/architecture/VOCAB_PIPELINE_SECOND_PASS_REVIEW.md`  
- ADR-034 (pgvector only), ADR-036 (governed semantic layers)

---

## 1. Directory map and entry points

### Top-level (relevant)

| Path | Role |
|------|------|
| `projects/LoanOps.Eakg/packages/eakg/semantic/` | **Vocab pipeline core** (discovery, termhood, structured corroboration, eval, release) |
| `projects/LoanOps.Eakg/packages/eakg/ontology_review.py` | Steward `decide()` + publish CLI surface |
| `projects/LoanOps.Eakg/packages/eakg/sql/eakg_artifacts.sql` | Postgres artifact schema (JSONB append-only; **no Alembic**) |
| `projects/LoanOps.Pipelines/packages/pipelines/catalog.py` | Pipeline registry: `semantic_vocabulary`, `semantic_structured_index`, … |
| `projects/LoanOps.Docs/packages/docs/` | Confluence/local MD crawl + sectioning + pgvector embed |
| `projects/LoanOps.Rag/`, `projects/LoanOps.Safety/` | Chunk/ingest helpers; PII scrub used by policy crawl |
| `projects/LoanOps.Db/` | Read-only SQL **query** client — **not** schema-introspect vocab extractor |
| `apps/web_ui/src/studio/` | Knowledge Studio review UI (React; **not** Streamlit) |
| `apps/agent_api/` | `/ontology/*` + pipeline run APIs |
| `data/eval/semantic/` | Escrow gold JSONL |
| `data/eakg/`, `data/pipeline_store/` | Registry, pilot reports, run artifacts |
| `confluence/` | Local Confluence dump / MCP→MD helpers |
| `_vocab_smoke.py` | Ad-hoc smoke (repo root) |

**There is no** `./vocab_pipeline` package, standalone `cli.py` for vocab-only, or Alembic tree. Orchestration is LoanOps Pipelines catalog + Agent API, not a Typer `ingest/extract/...` CLI.

### Primary entry points

| Entry | How |
|-------|-----|
| Vocab discovery | `run_vocabulary_discovery` ← catalog `semantic_vocabulary` |
| Structured index build | `build_structured_index` ← catalog `semantic_structured_index` |
| Structured corroboration | `run_structured_corroboration` (optionally from vocab params) |
| Review | `ontology_review.decide` + Studio `CandidatePanel` |
| SKOS pack | `semantic/release.py` `publish` — **approved/modified only** |
| Eval | `semantic/eval_metrics.py` + gold under `data/eval/semantic/` |

### Stack reality vs brief “reference stack”

| Brief | Repo today |
|-------|------------|
| uv + Python 3.11 | Yes |
| Postgres + pgvector | Yes (docs/API/ontology_concepts); no separate vector DB |
| sqlalchemy 2 + alembic | Artifact store uses SQL DDL/`ensure_schema`; **no Alembic** |
| spaCy / GLiNER | spaCy present for PII/safety cold-start; **unused by vocab extractors**. GLiNER **absent** |
| Streamlit / Label Studio | **Absent** — React Knowledge Studio |
| litellm / instructor | Chat via `get_chat_provider()`; JSON mode + hand parsers — **not** Instructor |
| rdflib + pyshacl | Yes (CapabilityKg + release self-check) |
| Typer vocab CLI | **Absent** (ontology_review has argparse CLI; pipelines via API/catalog) |

---

## 2. Pipeline stage matrix

Legend: **DONE** = production-usable for stated job · **PARTIAL** = exists with material gaps · **MISSING** = not present for vocab path.

| Stage | Status | Paths | Quality note (one line) |
|-------|--------|-------|-------------------------|
| **Ingestion + parsing** | PARTIAL | `projects/LoanOps.Docs/packages/docs/crawl_pipeline.py`, `policy_source.py`, `html_sections.py`, `ingest.py` | Confluence HTML→MD + local MD with content-hash incremental crawl/embed; **PDF/DOCX/XLSX attachments skipped**; MarkItDown used for HTML only. |
| **Document / chunk store** | PARTIAL | `sop_page_cache`, crawl manifest KV, `vs_docs` pgvector | Page/section oriented for vocab (`_split_sections`); **no first-class `document`/`chunk`/`mention` relational tables** with char offsets. |
| **Structured-source extractors (DB / OpenAPI)** | PARTIAL | `semantic/structured_index_build.py`, `structured_vocab.py`, EAKG OpenAPI/`spec_cache`, Roslyn interface | OpenAPI + Roslyn symbols → `semantic.structured_index.{domain}` then corroboration (hiddenLabel + evidence); **SQL schema introspection MISSING**; GraphQL/React/JIRA deferred. |
| **Prose extractors** | PARTIAL | `semantic/vocabulary.py` (`_structural`, `_llm_pass`) | Structural: headings, “X means”, acronym regex, bold terms; LLM grounded extract with quote-in-section check. **No spaCy POS, no GLiNER, no C-value as *generator*** (C-value scores existing candidates only). |
| **Normalization** | PARTIAL | `semantic/state.py` `normalize_label` / `normalize_label_v1`, `signature_migrate.py` | NF-ish via regex: camel/snake/kebab split + lower + WS collapse; **no NFKC, no acronym-preserving case-fold, no head-noun lemmatization, no versioned boilerplate stoplist data files**. |
| **Abbreviation handling** | PARTIAL | `_ACRONYM` in `vocabulary.py`; `kind=acronym` | Regex Schwartz-Hearst-ish pairs on lines; **no dedicated Schwartz-Hearst impl, no abbreviation expansion map as versioned data**. |
| **Dedup** | PARTIAL | `normalize_label` signature identity; `_duplicate_suggestions` | Exact identity via signature/normalized key; near-dup = embedding NN suggestions with `requires_review: true` — **never auto-merge** (tested). |
| **Synonym / variant detection** | PARTIAL | `relation_check.py`, nesting hints, alt_label decide | Optional LLM/heuristic relation type on duplicate pairs; suggestions only. **No spelling_variant / abbreviation-of typed `relation_suggestion` table**. |
| **Clustering / concept grouping** | MISSING | — | Ambiguity flag by divergent defs (`_flag_ambiguity`); **no HDBSCAN/agglomerative clustering as suggestions**. |
| **Enrichment (definitions / type hints)** | PARTIAL | LLM items + structural definition lines; `label_generated` | Definitions come with quotes when LLM keeps them; **no `extracted` vs `generated` definition label beyond `label_generated` for terms**; type-hint decision questions absent. |
| **Scoring** | PARTIAL | `termhood.py`, `confidence.py` | Interpretable C-value/DF/weirdness composite + queue_cap; separate heuristic confidence. **No source_authority/dispersion/structural component board, no calibration/LightGBM** (P7 deferred). |
| **Evidence model** | PARTIAL | Evidence locator on candidate JSON; `_sop_evidence`, `coerce_evidence` | Quote + `source_type`/`source_id`/`version`/`locator`/`stale`/`quote_hash`. **Not mention-primary**: no char start/end, chunk_id, extractor version row, or `candidate_mention` join table. |
| **Review workflow** | PARTIAL | `ontology_review.py`, `semantic/governance.py`, Studio `CandidatePanel` / `EvidenceDrawer` | Human decide events (approve/reject/merge/split/alt_label/defer/…); denylist + no self-approve. **App-enforced only** — DB cannot prevent fabricating `status=approved` in raw JSONB. No Streamlit triage queues. |
| **Evaluation / tests** | PARTIAL | `eval_metrics.py`, gold JSONL, `extraction_runs.py`, many `test_*vocab*` | precision@K, evidence_validity, Cohen κ helpers exist; **not a hard CI gate**; missing span-level P/R, over-merge rate, ECE, ablation runner as productized suite. |
| **Orchestration** | PARTIAL | Pipelines catalog + `eakg_pipeline_runs` | Incremental-ish via section_hash LLM cache + crawl content_hash; **no Typer stage CLI; no Prefect/Dagster**. Run provenance partial (prompt_version, model, extraction block) — **git SHA / config hash not systematically recorded on every run**. |
| **SKOS export** | DONE (with caveats) | `semantic/release.py` | SemVer SKOS/OWL pack from **approved/modified** only; pyshacl soft self-check. Broader/related can enter via later layers if approved — **vocab stage itself does not auto-write ontology**. Packs live in KV; GraphDB upload of SKOS not required for current expand path. |

---

## 3. Deviations from Non-Negotiable Design Rules

| # | Rule | Deviation |
|---|------|-----------|
| 1 | Status lifecycle + **DB constraint**: only human `review_event` → `approved` | Status folded from append-only `eakg_decisions` JSONB in app code. **No trigger/CHECK**. Proposal payloads can carry `"status": "proposed"` only by convention; a malicious/raw write could set approved without a decide event. Lifecycle names differ (`under_review` vs `in_review`; `merged` vs `merged_into(X)` field). |
| 2 | Evidence = **mentions** with offsets, chunk ids, extractor name/version, raw score | Evidence is **quote+locator blobs** hung on candidates. Mentions in `kg_extract` are gazetteer hits for Stage-6 KG, not vocab mention store. **Offsets absent.** |
| 3 | Hybrid tiered extraction (cheap everywhere; LLM shortlist) | Structural + LLM on sections (LLM capped by `max_sections` / queue). Termhood **ranks** after extract; does not pre-filter generators. No GLiNER / spaCy tier. |
| 4 | Structured sources first-class (DB + OpenAPI dedicated parsers) | OpenAPI/Roslyn **corroboration** first-class; **DB schema extractor missing**. Identifier split exists in normalize; abbreviation-as-variant retention incomplete vs brief. |
| 5 | LLM: Pydantic+Instructor, temp 0, prompt hash cache, **verbatim evidence_quote verified**, def `extracted`/`generated` | Quote **substring** check in section text; cache by section_hash+prompt_version+model. **Not Instructor/JSON-schema typed**; temp not explicitly forced in this module; definition provenance weaker than term `label_generated`. |
| 6 | Suggest, never silently merge | **Honored** for embedding dups (`requires_review`, tests). Nesting hints / relation_check are suggestions. |
| 7 | Decision signals = scored features, not evidence | `signals` / `composite_score` / `extraction` on candidate JSON — good direction. **Not** normalized `decision_result` / `score` tables with model/question/input hashes. |
| 8 | Idempotent, versioned, replayable | Section-hash LLM cache + content-hash crawl help. **No full run manifest** (git SHA, config hash, all model/prompt hashes) as first-class `pipeline_run` contract matching the brief. |
| 9 | ACL / sensitivity gate; log external sends | Crawl PII scrub (`scrub_text` / Presidio). **`acl_tags` not propagated** onto evidence. No per-call “what text went to which external LLM” audit log beyond generic telemetry. |
| 10 | Boring tools; Postgres+pgvector; no LangChain backbone | **Mostly aligned**. GraphDB used for **engineering/capability** graphs (separate from vocab SKOS KV) — not a vocab graph DB. |

### Product-scope tension (critical)

Brief: pipeline must **never build an ontology**; output = SKOS controlled vocabulary of human-approved terms only.

Repo: ADR-036 deliberately runs **six layers** (vocabulary → metadata → taxonomy → thesaurus → ontology → KG) with separate discovery pipelines. Vocabulary stage itself writes **proposed** candidates only and publish emits packs from approved rows — but **downstream layers exist and are first-class**. Closing this gap is a **product decision**, not a missing import.

---

## 4. Test coverage and untested areas

### Present (representative)

| Area | Tests |
|------|-------|
| Vocab discovery smoke / params | `test_semantic_vocabulary.py` |
| Evidence locator / stale / coerce | `test_vocab_evidence_locator.py` |
| Termhood / queue_cap | `test_termhood.py` |
| Structured corroboration + index build | `test_structured_vocab.py`, `test_structured_index_build.py` |
| Normalize v2 / signature migrate | `test_normalize_label_v2.py` (+ migrate coverage elsewhere) |
| No embedding auto-merge | `test_no_embedding_automerge.py` |
| Eval metrics | `test_vocab_eval_metrics.py` |
| Split / alt_label decide | `test_decide_split_alt_label.py` |
| Relation check | `test_relation_check.py` |
| Extraction runs | `test_extraction_runs.py` |
| Governance | `test_semantic_governance.py`, `test_ontology_governance.py` |
| Docs incremental hash | `projects/LoanOps.Docs/.../test_ingest.py` |

### Untested / weak vs brief

- Char-offset / span round-trip correctness (N/A today — model lacks offsets)
- DB constraint: “approved without review_event” impossible
- PDF/DOCX parse fidelity samples
- SQL schema extractor
- GLiNER / spaCy extractors
- Clustering polysemy (context-embedding split)
- Quote verification for **definitions** as distinct from term labels
- ACL tag propagation
- Full SKOS SHACL gate as hard publish blocker (soft self-check today)
- Run-over-run diff / ablation / ECE / over-merge rate as CI
- Instructor/schema-validated LLM payloads
- Streamlit review flows (UI tests exist partially for Studio, not Streamlit)

---

## 5. Technical risks

1. **Evidence fidelity without offsets** — stewards see quotes; cannot programmatically highlight exact spans or prove mention≠snippet drift after re-parse.  
2. **App-only approval integrity** — JSONB proposals/decisions trust fold logic; no DB trigger.  
3. **Empty structured index in practice** unless `semantic_structured_index` (or `rebuild_structured_index`) run before corroboration.  
4. **Low pilot precision** historically (~0.057 escrow) — ranking/faithfulness work partially landed; gate still report-only.  
5. **LLM path sends section text** (post-scrub) to chat provider — sensitivity/ACL logging incomplete for multi-tenant or restricted spaces.  
6. **No Alembic** — schema evolution is hand SQL + `ensure_schema`; conflicts with brief’s “migrations only via alembic.”  
7. **Dual review surfaces risk** if Streamlit added beside Studio without single decide API.  
8. **Ontology-layer creep** vs “vocab-only” brief — easy to accidentally scope-expand into taxonomy/OWL while closing vocab gaps.  
9. **Idempotency holes** — force flags, cache keys omitting full prompt hash of system+user template body, non-pinned temperature.  
10. **Hardcoded domain habits** — e.g. docs query expansion historically hardcoded domain list (called out in prior reviews); watch for similar shortcuts.

---

## 6. Proposed gap-closing plan (ordered milestones)

**Strategy:** extend the existing `semantic/` + Docs + Pipelines path (**no second platform**). Remap brief M1–M10 onto gaps. Prefer small reviewable branches `milestone/<n>-<slug>`.

Sizes: **S** ≤ ~1–2 days · **M** ~3–5 days · **L** ≥ 1 week.  
**Breaking** = requires steward/API/storage contract change or migration of existing candidates.

### M1 — Approval integrity + evidence hardening (remap brief M1)

| | |
|--|--|
| **Scope** | Keep event-sourced store; add Postgres constraints/triggers (or normalized `review_event` table fed from decide) so `approved` cannot exist without a human decide event; extend evidence schema with optional `char_start`/`char_end`/`chunk_id`/`extractor` when available; span unit tests. Do **not** greenfield all 12 tables unless Q1 chooses that. |
| **Files** | `sql/eakg_artifacts.sql`, `artifact_store.py`, `ontology_review.py`, `semantic/state.py`, `semantic/vocabulary.py`, new tests |
| **Acceptance** | Attempt to mark approved without decide event fails at DB; evidence with offsets round-trips; existing Studio decide still works |
| **Size** | M · **Breaking**: soft (additive columns/trigger); hard if full relational rewrite |

### M2 — Parsing QA (Confluence/MD first; PDF opt-in later)

| | |
|--|--|
| **Scope** | Structure-preserving section paths already partial — harden header/footer/boilerplate strip; sample parse-fidelity checks; propagate `acl_tags` from crawl → evidence; content-hash caching audit. PDF/DOCX behind explicit approval (MarkItDown file path). |
| **Files** | `docs/crawl_pipeline.py`, `html_sections.py`, `policy_source.py`, evidence writers, fidelity fixtures under `data/` or `tests/fixtures/` |
| **Acceptance** | Golden HTML→section fixtures; acl_tags on ≥1 evidence path; unchanged pages skip reprocess |
| **Size** | M · **Breaking**: no |

### M3 — Structured extractors completion

| | |
|--|--|
| **Scope** | Keep OpenAPI/Roslyn builder; add SQL schema introspection extractor (tables/columns/comments/enums/FKs) writing same `structured_index` contract; improve identifier split for `HTTPServerError`, `cust_ord_dt` abbreviation-as-variant. |
| **Files** | `structured_index_build.py`, new `schema_vocab.py` (or similar), `LoanOps.Db` inspect helper, tests, catalog params |
| **Acceptance** | Fixture DB schema → index symbols; corroboration attaches evidence; no auto-approve |
| **Size** | M · **Breaking**: no (additive source_type) |

### M4 — Prose extraction interface + normalization upgrade

| | |
|--|--|
| **Scope** | Introduce `extract(chunk_id, text) -> list[Mention]` Protocol; keep structural+LLM as adapters; add spaCy patterns **only if approved** (ADR/dep); C-value optional generator pass; versioned stoplists/acronym maps as data files; NFKC + acronym-aware normalize. GLiNER deferred unless approved. |
| **Files** | new `semantic/extractors/`, `state.py` normalize, `data/vocab/*.yaml`, `vocabulary.py` wiring |
| **Acceptance** | Mentions retain surface+normalized key+extractor version; golden normalize cases; structural still default-on |
| **Size** | L · **Breaking**: possible signature churn → use `signature_migrate` |

### M5 — Dedup / synonyms / grouping as suggestions

| | |
|--|--|
| **Scope** | Persist typed `relation_suggestion`-shaped records (can be KV/JSONB first); pair signals (cosine, shared context, acronym, schema, lexical); contrast check (debit/credit); optional clustering **suggestions only**; polysemy flag via context embed split. |
| **Files** | `relation_check.py`, `vocabulary._duplicate_suggestions`, new suggestion store helpers, tests |
| **Acceptance** | No silent merges; Studio or API lists suggestions with scores; contrast pairs not synonym-suggested |
| **Size** | M · **Breaking**: no |

### M6 — Scoring board + optional calibration

| | |
|--|--|
| **Scope** | Expand `signals` / `components_json` (termhood, source_authority, extractor_agreement, dispersion, definitional_evidence, structural, penalties); keep heuristic default; calibration/LightGBM **gated** on ≥N steward labels (aligns with deferred P7). |
| **Files** | `termhood.py`, `confidence.py`, optional `scoring/calibrate.py`, tests |
| **Acceptance** | Component breakdown visible on candidate; queue_cap uses composite; ML path off by default |
| **Size** | M · **Breaking**: no |

### M7 — DecisionProvider + LLM enrichment guardrails

| | |
|--|--|
| **Scope** | `DecisionProvider` Protocol (heuristic / constrained-LLM / optional httpx); versioned question defs as data; Instructor or JSON-schema validation; prompt **content** hash; definition extractive-only with quote verify; cost/cache/retry wrappers via Common providers. |
| **Files** | new `semantic/decision/`, `vocabulary._llm_pass` refactor, provider_contracts if new SDK, tests |
| **Acceptance** | Failed quote verify discarded; cache hit on identical prompt+input hash; no raw path bypassing sensitivity gate |
| **Size** | L · **Breaking**: soft (provider interface) |

### M8 — Review workflow UX

| | |
|--|--|
| **Scope** | Prefer **extend Knowledge Studio** triage queues (fast-accept / uncertain / merge / ambiguity / long-tail) over new Streamlit unless Q3 says otherwise. Highlight spans when offsets exist; every action → decide event; rejection codes → stoplist updates; stale evidence when source hash changes. |
| **Files** | `apps/web_ui/src/studio/*`, `ontology_routes.py`, governance stoplist writers |
| **Acceptance** | Queues filterable; approve writes decide event; stale badge on changed sources |
| **Size** | M–L · **Breaking**: no |

### M9 — Evaluation harness as gate

| | |
|--|--|
| **Scope** | Wire gold import/export; frozen split; metrics: key-level P/R/F1, P@K, merge P/R + over-merge, quote-verify rate; golden-file regression; run-diff report. Report-only → optional CI job. |
| **Files** | `eval_metrics.py`, `extraction_runs.py`, `data/eval/semantic/`, scripts under `scripts/` |
| **Acceptance** | One command reproduces escrow report; κ on dual-annotator file; thresholds not lowered |
| **Size** | M · **Breaking**: no |

### M10 — Orchestration + SKOS export polish

| | |
|--|--|
| **Scope** | Typer (or thin CLI) stages wrapping catalog entrypoints; run manifest (git SHA, config hash, model/prompt versions); SKOS export approved-only with **hard** pyshacl; incremental by content hash documented. Prefect/Dagster **only if explicitly approved**. |
| **Files** | new `scripts/vocab_cli.py` or package CLI, `release.py`, pipeline run payload shape |
| **Acceptance** | `export-skos` emits only approved; SHACL fail blocks publish when strict=true; rerun same config is noop on unchanged hashes |
| **Size** | M · **Breaking**: strict SHACL may block current publishes until defs fixed |

### Explicitly deferred / skip unless confirmed

- Greenfield relational mega-schema replacing proposals/decisions (unless Q1 = rewrite)  
- Streamlit + Label Studio (unless Q3)  
- GLiNER / Docling / spaCy-as-primary without dep approval  
- JIRA / Excel adapters before PII + CredentialBroker policy (existing P6)  
- Building or expanding ontology/taxonomy layers as part of vocab milestones (Q2)

---

## 7. Mapping: brief targets vs repo

| Brief milestone | Repo fit |
|-----------------|----------|
| M1 Evidence schema | Partially reinvented as candidate+evidence JSON; needs integrity+offsets |
| M2 Parsing QA | Docs crawl strong for HTML/MD; binaries missing |
| M3 Structured | OpenAPI/Roslyn done; SQL missing |
| M4 Prose + normalize | Structural+LLM+termhood; spaCy/GLiNER/normalize depth missing |
| M5 Dedup/syn/group | Suggestions exist; typed persistence/clustering thin |
| M6 Scoring | Termhood+confidence; calibration missing |
| M7 Decision/LLM | Partial grounded LLM; DecisionProvider missing |
| M8 Review | Studio+decide strong; triage queues / Streamlit missing |
| M9 Eval | Metrics+gold exist; not gated |
| M10 Orch/export | Catalog+SKOS publish; Typer/run manifest thin |

---

## 8. STOP — confirmation required

STEP 0 complete. **No implementation started.**

Confirm or amend the milestone order (especially M1 storage strategy and product Q2) before any `milestone/*` branch work.
