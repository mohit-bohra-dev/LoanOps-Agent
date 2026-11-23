# SOP Ontology Extraction — Story

## Problem

After humans approve a domain ontology, SOP sections should be tagged with those concepts so paraphrase retrieval and EAKG capability hints improve — without re-embedding every page when the ontology changes.

## Goals

- Extract using only Core + active approved SemVer releases.
- Validate RDF with SHACL; quarantine failing sections.
- Boost retrieval via side-store `docs.section_concepts` joined by `section_key`.
- Surface related capabilities as non-citable hints; agent still makes tool calls for `tool:` cites.

## Non-goals

- Reading pending/rejected candidates.
- Stamping concepts into chunk metadata (would force re-embed).
- Authorizing API calls from process/ontology data (ADR-028).

## Success Criteria

- Gate 3 paraphrase improvement or explicit disable of boost with RDF retained.
