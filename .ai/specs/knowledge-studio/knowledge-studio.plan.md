# Knowledge Studio — Implementation Plan

**Story**: [knowledge-studio.story.md](./knowledge-studio.story.md)  
**Spec**: [knowledge-studio.spec.md](./knowledge-studio.spec.md)

## Status

| Phase | Status |
|-------|--------|
| Spec artifacts | done |
| Backend releases + artifact | done |
| Backend graph view | done |
| Frontend shell + api | done |
| Candidate panel + layers | done |
| Sources + taxonomy | done |
| Graph explorer | done |
| RDF / validation / releases | done |
| Wire + cleanup | done |
| Gates + docs | done |

## Todos

- [x] be-releases-artifact — `GET .../releases` and `.../artifact`
- [x] be-graph — `graph_view.py` + `GET /kg/graph`
- [x] fe-shell-api — `api.ts` + `KnowledgeStudio.tsx`
- [x] fe-candidate-panel — CandidatePanel + LayerStage
- [x] fe-sources-taxonomy — SourcesStage + TaxonomyStage
- [x] fe-graph — vis-network GraphExplorer + GraphStage
- [x] fe-rdf-validation-releases — Rdf / Validation / Releases stages
- [x] wire-cleanup — EvalPortal tab swap; delete old views
- [x] gates-docs — build, lint, pytest, mypy, graphify, TASKS, logs
