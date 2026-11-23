# SOP Ontology Governance — Story

## Problem

New SOP domains arrive without a predefined ontology. Forcing experts to hand-author every concept blocks coverage. Silent auto-updates of an ontology would break trust and citations.

## Goals

- Discover candidate concepts, rules, and relationships from SOP sections without a domain ontology.
- Humans approve, reject, merge, or modify candidates before anything becomes active.
- Published domain extensions are immutable SemVer releases; never silently mutate approved ontology during ingest.

## Non-goals

- Changing Core Ontology through the portal (Core stays git + ADR).
- Using pending/rejected candidates for extraction or retrieval.
- Automatic cascade of discovery after crawl.

## Success Criteria

- First domain release published from discovery output.
- Rejected signatures stay suppressed across reruns unless evidence grows materially.
