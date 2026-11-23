# SOP Ontology Governance — Spec

## Layers

- **Core** in `ontology.ttl` / `ontology.py` / `shapes/core.shapes.ttl` — git only.
- **Domain extensions** — immutable SemVer under `ontology.release.<domain>.<version>` with pointer `ontology.active.<domain>`.

## Discovery

`sop_to_ontology_discovery` (manual): structural pass + cached grounded LLM extract + embedding clustering. Writes `pending_review` only. Signature dedupe. Budget params + dry_run cost.

## Review

`packages/eakg/ontology_review.py`: append-only decide events; revision locks; draft staging; SemVer (patch/minor/major); `owl:deprecated` + `replacedBy`; publish SHACL self-check; rollback endpoint.

Routes under `/ontology/*` require API key scopes `ontology.review` / `ontology.publish`.
