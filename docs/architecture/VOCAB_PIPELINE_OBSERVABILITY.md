# Vocabulary & Ontology Pipeline Observability (ADR-037)

> Production observability contract for the LLM-free Vocabulary Extraction Platform (`LoanOps.Vocab`), downstream semantic ontology layers (`LoanOps.Eakg`), pipeline runner (`LoanOps.Pipelines`), and `/vocab/*` API routes (`LoanOps.AgentApi`).

## 1. Stream Contract

`VocabObservability` writes to four separated streams (both Python stdlib `logging` and JSONL under `logs/vocab/{YYYY-MM-DD}/`, shipped to CloudWatch via ECS stdout):

| Stream | Purpose | Sinks | Volume |
|---|---|---|---|
| `vocab.app` | Lifecycle, status transitions, warnings, errors | `logging.getLogger("vocab.app")` + `logs/vocab/{date}/vocab_app.jsonl`; ECS stdout → CloudWatch | ~10–20 lines per run |
| `vocab.run_metrics` | Stage counts, durations, extractor/scoring versions | `logging.getLogger("vocab.run_metrics")` + `logs/vocab/{date}/vocab_run_metrics.jsonl` + `TelemetryProvider.record_metric` (fail-open) | One per stage |
| `vocab.eval` | Benchmark and gold evaluation metrics | `logging.getLogger("vocab.eval")` + `logs/vocab/{date}/vocab_eval.jsonl` + `vocab_eval_runs` table | One summary + N benchmarks |
| `vocab.debug_trace` | Per-segment / per-extractor detail, tracebacks | Local JSONL (`logs/vocab/{date}/vocab_debug_trace.jsonl`) + DEBUG logger, gated | Off by default |

**Audit is separate from these four streams.** Governance and LLM egress events (`semantic.vocab.promote`, `semantic.decide`, `semantic.publish`, `semantic.llm.egress`) are emitted via `get_audit_sink_provider()` (`AuditEvent`), carrying IDs, counts, and hashes — never raw document text or prompt bodies.

Systems of record (`vocab_runs`, `vocab_run_extractors`, `eakg_pipeline_runs`, `eakg_decisions`, KV packs) are not duplicated in logs. Logs carry correlation IDs, counts, versions, and safe evidence references only.

---

## 2. Correlation IDs

| Field | Value | When |
|---|---|---|
| `pipeline_run_id` | ADR-033 ledger `run_YYYYMMDD_HHMMSS_xxxx` | Catalog-triggered runs (`runner.py` injects `params["_pipeline_run_id"]`) |
| `vocab_run_id` | Orchestrator `vrun-{ts}-{hex}` | Every vocab run |
| `extraction_run_id` | Equals `vocab_run_id` | Legacy alias field only |
| `eval_id` | `eval-{ts}` | Benchmark records, plus child `vocab_run_id` list |
| `stage_id` | `{component}.{stage}` | Always |
| `candidate_id` | Signature | Only `promote`, `propose_write` sample, `decide`, and `debug_trace` |
| `obs_trace_id` | `uuid4` | API-triggered paths (`/vocab/runs`, `/vocab/runs/{id}/promote`, `/vocab/eval/benchmark`) |

Persistence link: `VocabRunRecord.pipeline_run_id` (`str | None = None`) and `sql/002_vocab_run_pipeline_link.sql` (`ALTER TABLE vocab_runs ADD COLUMN IF NOT EXISTS pipeline_run_id TEXT NULL`).

```mermaid
flowchart LR
  Runner["pipelines.runner run_*"] -->|"_pipeline_run_id"| Discovery[vocab.discovery]
  Discovery --> Orch["ExtractionOrchestrator vrun-*"]
  Api["/vocab/runs obs_trace_id"] --> Orch
  Orch --> AppS[vocab.app]
  Orch --> MetS[vocab.run_metrics]
  MetS -.-> Tel[TelemetryProvider]
  Discovery -->|propose_write| AppS
  Promote["/vocab/runs/id/promote"] -.-> Audit[AuditSink]
  Eval[EvaluationService eval-*] --> EvalS[vocab.eval]
  Decide["ontology_review.decide/publish"] -.-> Audit
  LlmLayers[assist competency thesaurus] -.->|"hash-only egress"| Audit
```

---

## 3. Stage Matrix

All stages emit one `stage_end` envelope, or `stage_fail` on error. `stage_start` is emitted only for `vocab.ingest` and `vocab.extract.*`.

### A. Vocab Platform (`LoanOps.Vocab`)

| `stage_id` | `counts.input` | `counts.output` | `versions` | Errors / Warnings | `refs` |
|---|---|---|---|---|---|
| `vocab.validate` | `selected_extractors` | `errors`, `warnings` | `config_schema` | Invalid config → `run_end` failed | — |
| `vocab.ingest` | `requested_sources` | `documents`, `segments`, `chars` | `source_version` | Empty corpus → `WARN` | `doc_id_sample` (≤5) |
| `vocab.extract.<extractor_id>` | `segments` | `mentions`, `unique_terms` | `tool_version`; `spacy_model` for `spacy_np` | `ERROR` with `error_class`; message ≤200 chars, scrubbed | — |
| `vocab.aggregate` | `mentions` | `candidates` | `normalizer_version` | — | — |
| `vocab.relations` | `pairs_considered` | `hints` | `rapidfuzz_threshold` | Cap hit → `WARN` | — |
| `vocab.score` | `candidates` | `scored`, `above_queue_cap` | `scoring_version` | — | — |
| `vocab.persist` | `candidates` | `rows_written` | `store_backend` | Store error → `ERROR` | — |
| `vocab.extraction_run` | `records` | `written` (bool) | `EXTRACTOR_VERSION` | — | `path` only |
| `vocab.run_end` | — | `candidate_count`, `ok`, `failed`, `cancelled` | `extractors` map | `partial_success` → `WARN` | — |
| `vocab.discovery.propose_write` | `candidates` | `written`, `suppressed_rejected` | — | Integrity reject → `ERROR` | `candidate_id_sample` (≤10) |
| `vocab.structured.corroborate` | `index_entries` | `matched`, `unmatched` | `index_version` | — | `repository_id` |
| `vocab.promote` | `requested_ids` | `promoted_count` | — | Not found → `WARN` | `candidate_id_sample` (≤10) + Audit |
| `vocab.cancel` | — | `accepted` (bool) | — | — | — |

### B. Downstream Ontology Layers (`LoanOps.Eakg`)

| `stage_id` | Notes |
|---|---|
| `semantic.<layer>.load` / `.extract` / `.propose` | `metadata_schema`, `taxonomy`, `thesaurus`, `ontology`, `competency_question` |
| `semantic.<layer>.llm_call` | Aggregate per stage: `calls`, `cache_hits`, `model`, `prompt_version`. Also emits hash-only `semantic.llm.egress` audit |
| `semantic.kg.extract` | `facts_out`, SHACL violations |
| `semantic.concept_embeddings` | `vectors_written`, embedding model |
| `ontology.decide` | `action`, `layer`, `actor_id`, `candidate_id`, `duration_ms`. Audit `semantic.decide` |
| `ontology.publish` | `pack_version`, `approved_count`, SHACL result. Audit `semantic.publish` |

### C. Evaluation

| `stage_id` | Content |
|---|---|
| `vocab.eval.benchmark` | One record per benchmark label: `extractors`, child `vocab_run_id`, `wall_ms`, `candidate_count`, metrics (`partial_f1`, `precision_at_k`, `strict_precision_at_k`, `evidence_validity`, `duplicate_rate`) |
| `vocab.eval.summary` | `eval_id`, `best_benchmark`, `gold_sha256`, `gold_size`, `domain` |

Child runs started by `EvaluationService` set `context="eval"` so their `vocab.app` events drop to `DEBUG` (preventing 5x INFO log spam per benchmark).

---

## 4. Envelope Schema v1

```json
{
  "schema_version": "1",
  "ts": "2026-11-28T16:40:02.511Z",
  "stream": "vocab.run_metrics",
  "level": "INFO",
  "event": "stage_end",
  "stage_id": "vocab.extract.cvalue",
  "status": "ok",
  "pipeline_run_id": "run_20261128_164000_a1b2",
  "vocab_run_id": "vrun-20261128T164001Z-3f9c1a",
  "obs_trace_id": null,
  "domain": "escrow",
  "layer": "vocabulary",
  "duration_ms": 842.3,
  "counts": { "input": 50, "output": 318, "unique_terms": 141 },
  "versions": { "tool_version": "cvalue-v1", "scoring_version": "termhood-v2" },
  "refs": { "doc_id_sample": ["1823803188"] },
  "error": null
}
```

**Error shape:** `"error": {"class": "ValueError", "message": "<=200 chars, scrubbed>"}`.
Never include a traceback in `vocab.app`. Tracebacks are allowed in `vocab.debug_trace` only.

### Audit Payloads (`AuditEvent.payload`)

- `semantic.vocab.promote`: `schema_version`, `vocab_run_id`, `domain`, `promoted_count`, `candidate_id_sample`, `target_repo`, `user_id` (API key id, never raw key), `session_id` (`obs_trace_id`).
- `semantic.llm.egress` (EAKG LLM layers only): `provider`, `model`, `prompt_version`, `section_hash`, `prompt_char_count`, `response_char_count`, `cache`. Never send prompt or response text.
- `semantic.decide`: `domain`, `layer`, `candidate_id`, `action`, `reviewer`, `prior_revision`.
- `semantic.publish`: `domain`, `version`, `semver_change`, `concepts`, `shacl_valid`.

### Telemetry Metrics (`TelemetryProvider.record_metric`)

Metric names:
- `vocab.stage.duration_ms`
- `vocab.stage.output_count`
- `vocab.extractor.mentions`
- `vocab.extractor.failures`
- `vocab.run.candidates`
- `vocab.discovery.written`
- `vocab.discovery.suppressed`
- `vocab.promote.count`
- `vocab.eval.partial_f1`
- `semantic.llm.calls`
- `semantic.decide.count`

Attributes are strictly limited to `stage_id`, `extractor_id`, `domain`, `layer`, and `status`. Never use `candidate_id` or labels as metric attributes (cardinality guard).

---

## 5. Log Levels & Debug Gating

- **ERROR:** `stage_fail`, a run failing with zero successful extractors, store or integrity errors.
- **WARN:** `partial_success`, empty ingest (`segments == 0`), relation or queue cap hit, eval regression vs baseline.
- **INFO:** `stage_end` (non-eval context), `run_end`, promote, decide, publish.
- **DEBUG:** eval child runs (`context="eval"`), `vocab.debug_trace`.

Debug tracing is gated by `common_config.debug_trace` (also accepted from catalog `params["debug_trace"]`). No new env var is added (ADR-036/037 params-first rule).

---

## 6. Redaction Rules (`_scrub_payload`)

- **Key denylist (dropped recursively):** `raw_body`, `text`, `quote`, `surface_form`, `definition`, `section_text`, `prompt`, `response`, `inline_texts`.
- **Allowed refs:** `doc_id`, `segment_id`, `section_key`, `section_hash`, `quote_hash`, `start_char`, `end_char`.
- **Second layer:** regex PII scrubbing for SSN, email, and phone patterns.
- `inline_texts` from `/vocab/runs` request bodies is never logged; only count and total character length are logged.
- **Data at rest:** `vocab_candidate_evidence.quote` stores verbatim text by design for steward review and is governed by retention below, not by logging.

---

## 7. Retention

| Data | Retention |
|---|---|
| `vocab.app` / `vocab.run_metrics` JSONL, `logs/pipelines/*.log` | 14d local rotation; CloudWatch 14d |
| `vocab.eval` JSONL | 90d; `vocab_eval_runs` rows kept |
| `vocab.debug_trace` | 7d local, never shipped |
| Audit JSONL | 90d |
| `vocab_runs` + children (segments, candidates, evidence with quotes) | Non-promoted runs: 30d purge via `ON DELETE CASCADE`. Runs with promotions: kept (evidence backs proposals) |
| `extraction_runs/` + gold | Curated, kept with gold set |

*(Purge script/scheduler is deferred; `ON DELETE CASCADE` on `vocab_runs` already supports clean 30d deletion of non-promoted runs.)*

---

## 8. Quality SLOs (Warn-Only)

These SLOs emit `WARN` logs and do **not** alter the sacred agent eval gate:
1. `partial_f1` of `hybrid_ensemble` drops by > 20% relative to the previous `vocab_eval_runs` row for the domain.
2. `evidence_validity` < 0.95 (deterministic extractors provide exact offsets).
3. Any extractor failure rate > 5% over 7d.
4. `vocab.ingest` returns 0 segments on a scheduled run.
5. `vocab.discovery.suppressed / written` > 3 (signals a rejection loop).

Baseline reference: [`VOCAB_BASELINE.md`](VOCAB_BASELINE.md).
