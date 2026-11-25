# SOP Semantic Foundation — Spec

## Architecture

Six layers share one candidate stream model (`packages.eakg.semantic`):

| Layer | Pipeline param | Reads approved | Writes |
|-------|----------------|----------------|--------|
| vocabulary | `layer=vocabulary` | crawl sections | proposals |
| metadata_schema | `layer=metadata_schema` | crawl metadata + vocab | proposals |
| taxonomy | `layer=taxonomy` | vocab | broader/narrower proposals |
| thesaurus | `layer=thesaurus` | vocab (+ link graph) | related/exact/closeMatch |
| ontology | `layer=ontology` | vocab + taxonomy (+ thesaurus) | class/property/constraint |
| kg | `sop_to_knowledge_graph` | full active pack | GraphDB + joins |

Repository id: `semantic:<layer>:<domain>` (legacy `ontology:<domain>` ≡ ontology).

Release: `ontology.release.<domain>.<ver>` with `pack_schema: 2` and `layers` map;
legacy `candidates` retained for ontology_concepts back-compat.

## Status / actions

Statuses: `discovered | proposed | under_review | approved | rejected | deferred | deprecated`
(legacy `pending_review` → `proposed`).

Actions: approve, reject, merge, modify, unstage, claim, defer, comment, deprecate.

## Core Ontology 4.1.0

Adds SopDocument, ProcessInput, ProcessOutput, ProcessException, Activity;
hasInput/hasOutput/raisesException/governedBy/referencesSop; PROV alignment.

## Retrieval

- DocsService: altLabel/acronym keyword expansion; broader→narrower depth-1 cap.
- MCP `query_sop_knowledge`: templated SPARQL; `evidence_type` tags.
- GraphRAG: optional edges from approved KG; never citable.

## Invariants

- No silent mutation of approved packs during ingest/extract.
- No embedding auto-merge.
- No fabricated triples to satisfy SHACL.
- No new env vars / providers / Qdrant.
