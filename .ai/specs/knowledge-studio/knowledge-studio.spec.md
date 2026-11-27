# Knowledge Studio — Technical Specification

**Story**: [knowledge-studio.story.md](./knowledge-studio.story.md)  
**Depends on**: [sop-semantic-foundation](../sop-semantic-foundation/README.md) (ADR-036)

## Architecture

```
EvalPortal
  └─ KnowledgeStudio (stage shell)
       ├─ api.ts  →  Agent API /ontology/* /kg/* /pipelines/*
       ├─ CandidatePanel (shared HITL)
       ├─ Sources / Layer / Taxonomy / Graph / RDF / Validation / Releases stages
       └─ GraphExplorer (vis-network, Lens interaction model)
```

Reuse existing routes for candidates, decide, history, discover, publish, rollback,
diff, governance, validation, assist, competency questions, KG status/pages, and
pipelines. Add only three read-only endpoints.

## New API endpoints

### `GET /ontology/domains/{domain}/releases`

Returns `{ domain, active, releases: [{ version, published_at, published_by, change, shacl, concepts }] }`.

Implementation: scan `ontology.release.{domain}.*` KVs (same loop as `domain_changelog` in `governance.py`); active from `active_version`.

### `GET /ontology/domains/{domain}/artifact`

Query: `version?`, `layer?`, `format=turtle|nt|jsonld`.

- With `version`: load release turtle (or rebuild from release manifest if missing).
- Without: draft from approved rows via `build_domain_turtle`.
- Optional `layer` filters the manifest layers map.
- Re-serialize with rdflib for `nt` / `jsonld`.
- Response: `{ domain, version, layer, format, body, shacl }`.

### `GET /kg/graph`

Query: `domain`, `version?`, `focus?`, `depth=2`.

Builder: `packages/eakg/semantic/graph_view.py` → Lens shape:

```python
{
  "nodes": { "id": {"id", "type", "label", "parent", "meta"} },
  "edges": [ {"src", "dst", "kind", "meta": {"evidence": {...}}} ],
}
```

Node types: `concept`, `class`, `property`, `page`.  
Edge kinds: `broader`, `related`, `exactMatch`, `closeMatch`, `fact`.  
Fact edges carry `meta.evidence` from `kg.relation_facts.{domain}`.  
When `focus` set, keep only the `depth`-hop neighborhood.

## Frontend layout

`apps/web_ui/src/studio/`:

| File | Role |
|------|------|
| `KnowledgeStudio.tsx` | Stage bar, domain/reviewer/key header, counts |
| `api.ts` | Typed fetch + auth header + 409/403 handling |
| `components/CandidatePanel.tsx` | Shared review table + detail |
| `components/EvidenceDrawer.tsx` | Moved from eval/semantics |
| `components/GraphExplorer.tsx` | vis-network canvas |
| `stages/*.tsx` | One component per stage |

`EvalPortal`: replace `semantics` | `ontology` with `studio`. Delete old views.

Dependency: `vis-network` (+ `vis-data`).

## Governance (unchanged)

- Decide always sends `expected_revision`.
- Assist / discover never approve or publish.
- Publish blocked by server validation matrix + SHACL.

## Testing

- Route tests for releases, artifact formats, graph focus/depth (synthetic fixtures).
- Unit test `graph_view.build_graph_view`.
- Frontend: `tsc -b` + eslint; no new env vars; `check_project_refs` green.
