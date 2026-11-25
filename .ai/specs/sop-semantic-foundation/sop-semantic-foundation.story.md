# SOP Semantic Foundation — Story

## Summary

Enterprise users need trustworthy business semantics extracted from SOPs so
agents can cite governed concepts, processes, and rules — not raw LLM guesses.

## Goals

- Discover and govern vocabulary, metadata schemas, taxonomies, thesauri, and
  ontology extensions from SOP content before generating a knowledge graph.
- Keep humans in the loop for every layer; only approved SemVer packs drive
  production extraction and retrieval.
- Preserve provenance from every fact back to SOP evidence.
- Reuse existing crawl, hybrid search, GraphDB, and HITL infrastructure.

## Non-goals

- Replacing document embeddings or making GraphRAG citable.
- Auto-merging concepts from embedding similarity alone.
- Inventing metadata values missing from source systems.
- Treating ontology relations as proof of a specific loan's operational state.
- New microservices, Qdrant, or new environment variables.

## User stories

1. As a knowledge steward, I can review proposed preferred terms and synonyms
   with SOP quotes, then approve a vocabulary release.
2. As a steward, I can see which SOP metadata fields are present vs missing and
   publish a schema that validates future crawls.
3. As a steward, I can approve broader/narrower and related-term links with
   evidence and cycle checks.
4. As a steward, I can approve ontology classes/properties built on the
   vocabulary and taxonomy.
5. As an operator, I can run ontology-guided KG extraction that quarantines
   SHACL failures and routes unknowns back to review.
6. As an agent consumer, I receive documented vs inferred facts with citations.

## Acceptance criteria

- Explicit crawl `ancestor_ids` does not inherit env `page_ids`.
- Embedding similarity never auto-merges candidates.
- Semantic pack publish emits SKOS + OWL + SHACL; active pointer updates.
- KG facts carry page, section, quote hash, ontology version, run id.
- Escrow pilot completes crawl → all layers → KG → retrieval smoke.
