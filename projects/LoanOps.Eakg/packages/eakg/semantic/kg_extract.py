"""Ontology-guided SOP knowledge graph extraction (ADR-036 Stage 6)."""

from __future__ import annotations

import logging
import re
from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.semantic.confidence import score_confidence
from packages.eakg.semantic.release import active_version, get_release, register_domain
from packages.eakg.semantic.state import (
    normalize_label,
    quote_hash,
    semantic_repository_id,
    signature,
)

_WS = re.compile(r"\s+")
_LOG = logging.getLogger(__name__)
_QUARANTINE_REPORT_MAX = 4000


def _pack_concepts(release: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for c in release.get("candidates") or []:
        if isinstance(c, dict):
            rows.append(c)
    layers = release.get("layers")
    if isinstance(layers, dict):
        for key in ("vocabulary", "ontology"):
            for c in layers.get(key) or []:
                if isinstance(c, dict):
                    rows.append(c)
    return rows


def _pack_properties(release: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    layers = release.get("layers") if isinstance(release.get("layers"), dict) else {}
    sources = list(release.get("candidates") or []) + list(
        layers.get("ontology") or []
    )
    for c in sources:
        if not isinstance(c, dict):
            continue
        if c.get("kind") in {"object_property", "data_property", "relationship"}:
            rows.append(c)
    return rows


def _gazetteer(concepts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Map normalized label/alt/hidden → concept row."""
    out: dict[str, dict[str, Any]] = {}
    for c in concepts:
        if c.get("kind") not in {
            "concept",
            "pref_term",
            "acronym",
            "class",
            "rule",
            "process_step",
            None,
            "",
        }:
            if c.get("kind") not in {"concept", "pref_term", "acronym", "class"}:
                continue
        labels = [
            str(c.get("pref_label") or c.get("label") or ""),
            *[str(a) for a in (c.get("alt_labels") or [])],
            *[str(h) for h in (c.get("hidden_labels") or [])],
        ]
        for lab in labels:
            n = normalize_label(lab)
            if n:
                out[n] = c
    return out


def _find_mentions(text: str, gazetteer: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    lowered = text.lower()
    hits: list[dict[str, Any]] = []
    for norm in sorted(gazetteer.keys(), key=len, reverse=True):
        if len(norm) < 3:
            continue
        if norm in lowered:
            idx = lowered.find(norm)
            quote = text[max(0, idx) : idx + len(norm) + 40].strip()
            hits.append({"concept": gazetteer[norm], "quote": quote[:120], "norm": norm, "idx": idx})
            lowered = lowered.replace(norm, " " * len(norm), 1)
    return hits


def _section_split(page_id: str, body: str) -> list[dict[str, str]]:
    from packages.eakg.ontology_discovery import _split_sections

    return [
        {
            "page_id": str(s["page_id"]),
            "section_key": str(s["section_key"]),
            "title": str(s["title"]),
            "text": str(s["text"]),
        }
        for s in _split_sections(page_id, body)
    ]


def _property_labels(prop: dict[str, Any]) -> list[str]:
    labs = [
        str(prop.get("pref_label") or prop.get("label") or ""),
        *[str(a) for a in (prop.get("alt_labels") or [])],
    ]
    return [normalize_label(x) for x in labs if x]


def _extract_relation_facts(
    section: dict[str, str],
    mentions: list[dict[str, Any]],
    properties: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Emit relation facts when property label appears between domain/range mentions."""
    if len(mentions) < 2 or not properties:
        return []
    text_l = section["text"].lower()
    facts: list[dict[str, Any]] = []
    for prop in properties:
        rel = prop.get("relation") if isinstance(prop.get("relation"), dict) else {}
        domain_n = normalize_label(str(rel.get("domain") or ""))
        range_n = normalize_label(str(rel.get("range") or ""))
        prop_labs = _property_labels(prop)
        if not prop_labs:
            continue
        # Find property cue in section text.
        cue = next((p for p in prop_labs if p and p in text_l), "")
        if not cue:
            continue
        cue_idx = text_l.find(cue)
        left = [m for m in mentions if int(m.get("idx") or 0) < cue_idx]
        right = [m for m in mentions if int(m.get("idx") or 0) > cue_idx]
        if not left or not right:
            continue
        subj = left[-1]
        obj = right[0]
        subj_lab = normalize_label(
            str(subj["concept"].get("pref_label") or subj["concept"].get("label") or "")
        )
        obj_lab = normalize_label(
            str(obj["concept"].get("pref_label") or obj["concept"].get("label") or "")
        )
        # Soft domain/range: if declared, require match on kind/label; else accept.
        if domain_n and domain_n not in {subj_lab, normalize_label(str(subj["concept"].get("kind") or ""))}:
            # Still allow if domain empty-ish match against class name
            if domain_n not in subj_lab and subj_lab not in domain_n:
                continue
        if range_n and range_n not in {obj_lab, normalize_label(str(obj["concept"].get("kind") or ""))}:
            if range_n not in obj_lab and obj_lab not in range_n:
                continue
        span = section["text"][max(0, cue_idx - 20) : cue_idx + len(cue) + 40].strip()
        facts.append(
            {
                "kind": "relation",
                "predicate": str(prop.get("pref_label") or prop.get("label") or cue),
                "subject": subj_lab,
                "object": obj_lab,
                "quote": span[:120],
                "quote_hash": quote_hash(span),
                "section_key": section["section_key"],
                "property_id": prop.get("candidate_id") or prop.get("signature"),
            }
        )
    return facts


async def run_sop_to_knowledge_graph(params: dict[str, Any]) -> dict[str, Any]:
    """Extract mention + relation facts using the active semantic pack.

    ``mode``:
      - ``full`` (default): mentions + relations + process extract + GraphDB write
      - ``mentions``: section_concepts join only (no GraphDB write by default)
    """
    domain = str(params.get("domain") or "escrow").strip()
    mode = str(params.get("mode") or "full").strip().lower()
    write_graph = bool(params.get("write_graph", True))
    arts: AbstractEakgArtifactStore = params.get("_arts") or get_eakg_artifact_store()
    arts.ensure_schema()

    version = active_version(arts, domain)
    if not version:
        return {"status": "failed", "error": "no_active_ontology_release", "domain": domain}
    release = get_release(arts, domain, version)
    if not release:
        return {"status": "failed", "error": f"missing_release:{version}"}

    concepts = _pack_concepts(release)
    properties = _pack_properties(release)
    gazetteer = _gazetteer(concepts)
    if not gazetteer:
        return {"status": "failed", "error": "empty_gazetteer"}

    manifest = arts.get_kv("docs.crawl_manifest") or {}
    pages = manifest.get("pages") if isinstance(manifest.get("pages"), dict) else {}
    if not pages:
        return {"status": "failed", "error": "no_crawl_manifest"}

    page_versions = arts.get_kv("kg.page_versions") or {}
    if not isinstance(page_versions, dict):
        page_versions = {}

    section_concepts: dict[str, list[dict[str, Any]]] = {}
    unknowns: list[dict[str, Any]] = []
    facts_written = 0
    graph_written = False
    pages_processed = 0
    quarantined = 0
    graph_errors = 0
    run_id = str(params.get("run_id") or f"kg_{utc_now_iso()}")
    now = utc_now_iso()
    page_reports: list[dict[str, Any]] = []
    all_relation_facts: list[dict[str, Any]] = []

    for page_id, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "")
        version_s = str(entry.get("version") or "")
        prev = page_versions.get(str(page_id))
        if (
            isinstance(prev, dict)
            and prev.get("version") == version_s
            and prev.get("ontology_version") == version
            and not params.get("force")
        ):
            continue
        body = arts.get_sop_page(path) if path else None
        if not body:
            continue

        pages_processed += 1
        page_facts = 0
        page_relations: list[dict[str, Any]] = []
        sections = _section_split(str(page_id), body)
        for sec in sections:
            mentions = _find_mentions(sec["text"], gazetteer)
            tags: list[dict[str, Any]] = []
            for hit in mentions:
                concept = hit["concept"]
                label = str(concept.get("pref_label") or concept.get("label") or "")
                tags.append(
                    {
                        "concept_id": concept.get("candidate_id") or concept.get("signature"),
                        "label": label,
                        "confidence": score_confidence(
                            source="structural",
                            evidence=[
                                {
                                    "page_id": page_id,
                                    "quote": hit["quote"],
                                }
                            ],
                            grounded=True,
                        ),
                        "ontology_version": version,
                        "evidence_quote_hash": quote_hash(hit["quote"]),
                        "evidence_type": "documented",
                    }
                )
                page_facts += 1
            if tags:
                section_concepts[sec["section_key"]] = tags

            if mode == "full":
                rel_facts = _extract_relation_facts(sec, mentions, properties)
                for rf in rel_facts:
                    rf["page_id"] = str(page_id)
                    page_relations.append(rf)
                    page_facts += 1

            for m in re.finditer(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3})\b", sec["text"]):
                phrase = m.group(1)
                n = normalize_label(phrase)
                if n in gazetteer or len(n) < 5:
                    continue
                unknowns.append(
                    {
                        "label": phrase,
                        "page_id": str(page_id),
                        "section_key": sec["section_key"],
                        "quote": phrase,
                    }
                )

        if mode == "full":
            try:
                from packages.eakg.process_extract import extract_page, load_maps
                from packages.eakg.process_graph import maps_dir_default

                maps = load_maps(maps_dir_default())
                draft = extract_page(path or f"{page_id}.md", body, maps)
                if draft is not None:
                    page_facts += len(getattr(draft, "steps", []) or [])
            except Exception:  # noqa: BLE001
                pass

        # Always count extracted facts (even when GraphDB write is skipped).
        facts_written += page_facts
        all_relation_facts.extend(page_relations)

        if write_graph and mode == "full":
            try:
                from rdflib import Graph, Literal, Namespace, URIRef
                from rdflib.namespace import RDF, RDFS

                from packages.capability_kg.shacl_validate import validate_graph
                from packages.common.providers.factory import get_graph_store

                loanops = Namespace("https://loanops.local/ontology/")
                prov = Namespace("http://www.w3.org/ns/prov#")
                g = Graph()
                g.bind("prov", prov)
                g.bind("loanops", loanops)
                page_iri = URIRef(loanops[f"sop/{domain}/page/{page_id}"])
                run_iri = URIRef(loanops[f"sop/{domain}/run/{run_id}"])
                g.add((page_iri, RDF.type, URIRef(loanops["SopDocument"])))
                g.add((page_iri, RDFS.label, Literal(str(entry.get("title") or page_id))))
                g.add((page_iri, URIRef(loanops["ontologyVersion"]), Literal(version)))
                if entry.get("source_url"):
                    g.add(
                        (
                            page_iri,
                            URIRef(loanops["sourceUrl"]),
                            Literal(str(entry["source_url"])),
                        )
                    )
                if version_s:
                    g.add((page_iri, URIRef(loanops["pageVersion"]), Literal(version_s)))
                g.add((run_iri, RDF.type, prov.Activity))
                g.add((run_iri, URIRef(loanops["ontologyVersion"]), Literal(version)))

                labeled_concepts: set[str] = set()

                def _ensure_concept(norm_label: str, pref: str, definition: str) -> URIRef:
                    slug = norm_label.replace(" ", "_")
                    c_iri = URIRef(loanops[f"{domain}/concept/{slug}"])
                    key = str(c_iri)
                    if key in labeled_concepts:
                        return c_iri
                    labeled_concepts.add(key)
                    g.add((c_iri, RDF.type, URIRef(loanops["BusinessConcept"])))
                    g.add((c_iri, RDFS.label, Literal(pref or norm_label)))
                    # Only emit comment when pack has a real definition — missing → SHACL quarantine.
                    if definition.strip():
                        g.add((c_iri, RDFS.comment, Literal(definition.strip())))
                    return c_iri

                for sk, tags in section_concepts.items():
                    if not sk.startswith(f"{page_id}#"):
                        continue
                    sec_iri = URIRef(
                        loanops[f"sop/{domain}/section/{sk.replace('#', '/')}"]
                    )
                    g.add((sec_iri, RDF.type, URIRef(loanops["DocSection"])))
                    g.add(
                        (
                            sec_iri,
                            URIRef(loanops["sourcePageId"]),
                            Literal(str(page_id)),
                        )
                    )
                    g.add((page_iri, URIRef(loanops["hasSection"]), sec_iri))
                    g.add((sec_iri, prov.wasDerivedFrom, page_iri))
                    g.add((sec_iri, prov.wasGeneratedBy, run_iri))
                    for tag in tags:
                        norm = normalize_label(str(tag["label"]))
                        pack_row = gazetteer.get(norm) or {}
                        pref = str(
                            pack_row.get("pref_label")
                            or pack_row.get("label")
                            or tag["label"]
                        )
                        definition = str(pack_row.get("definition") or "")
                        c_iri = _ensure_concept(norm, pref, definition)
                        g.add((sec_iri, URIRef(loanops["mentionsConcept"]), c_iri))
                        g.add(
                            (
                                sec_iri,
                                URIRef(loanops["evidenceQuoteHash"]),
                                Literal(str(tag["evidence_quote_hash"])),
                            )
                        )
                        stmt = URIRef(
                            loanops[
                                f"sop/{domain}/stmt/{sk.replace('#', '/')}/{tag['evidence_quote_hash']}"
                            ]
                        )
                        g.add((stmt, RDF.type, prov.Entity))
                        g.add((stmt, prov.wasDerivedFrom, page_iri))
                        g.add((stmt, prov.wasGeneratedBy, run_iri))
                        g.add(
                            (
                                stmt,
                                URIRef(loanops["evidenceQuoteHash"]),
                                Literal(str(tag["evidence_quote_hash"])),
                            )
                        )

                for rf in page_relations:
                    for side in ("subject", "object"):
                        side_norm = normalize_label(str(rf[side]))
                        pack_row = gazetteer.get(side_norm) or {}
                        _ensure_concept(
                            side_norm,
                            str(
                                pack_row.get("pref_label")
                                or pack_row.get("label")
                                or rf[side]
                            ),
                            str(pack_row.get("definition") or ""),
                        )
                    subj_iri = URIRef(
                        loanops[
                            f"{domain}/concept/{normalize_label(rf['subject']).replace(' ', '_')}"
                        ]
                    )
                    obj_iri = URIRef(
                        loanops[
                            f"{domain}/concept/{normalize_label(rf['object']).replace(' ', '_')}"
                        ]
                    )
                    pred_iri = URIRef(
                        loanops[
                            f"{domain}/property/{normalize_label(rf['predicate']).replace(' ', '_')}"
                        ]
                    )
                    g.add((subj_iri, pred_iri, obj_iri))
                    fact_iri = URIRef(
                        loanops[f"sop/{domain}/fact/{rf['quote_hash']}"]
                    )
                    g.add((fact_iri, RDF.type, prov.Entity))
                    g.add((fact_iri, prov.wasDerivedFrom, page_iri))
                    g.add((fact_iri, prov.wasGeneratedBy, run_iri))
                    g.add(
                        (
                            fact_iri,
                            URIRef(loanops["evidenceQuoteHash"]),
                            Literal(rf["quote_hash"]),
                        )
                    )
                    g.add(
                        (
                            fact_iri,
                            URIRef(loanops["ontologyVersion"]),
                            Literal(version),
                        )
                    )

                conforms, report_text = validate_graph(
                    g, include_sop_metadata=True
                )
                if not conforms:
                    quarantined += 1
                    arts.put_kv(
                        f"semantic.kg_quarantine.{domain}.{page_id}",
                        {
                            "domain": domain,
                            "page_id": str(page_id),
                            "run_id": run_id,
                            "quarantined_at": now,
                            "report": str(report_text)[:_QUARANTINE_REPORT_MAX],
                        },
                    )
                    _LOG.warning(
                        "kg_extract quarantined page=%s domain=%s", page_id, domain
                    )
                else:
                    store = get_graph_store()
                    graph_iri = f"urn:loanops:sop_kg:{domain}:{page_id}"
                    await store.replace_named_graph(
                        graph_iri, g.serialize(format="turtle")
                    )
                    graph_written = True
            except Exception as exc:  # noqa: BLE001 — GraphDB optional in CI
                graph_errors += 1
                _LOG.warning(
                    "kg_extract graph error page=%s domain=%s: %s",
                    page_id,
                    domain,
                    exc,
                )

        page_versions[str(page_id)] = {
            "version": version_s,
            "ontology_version": version,
            "extracted_at": now,
            "run_id": run_id,
            "facts": page_facts,
            "relations": len(page_relations),
        }
        page_reports.append(
            {
                "page_id": str(page_id),
                "title": str(entry.get("title") or ""),
                "facts": page_facts,
                "relations": len(page_relations),
            }
        )

    prev_join = arts.get_kv("docs.section_concepts") or {}
    join_inner = prev_join.get("sections") if isinstance(prev_join, dict) else None
    if not isinstance(join_inner, dict):
        join_inner = prev_join if isinstance(prev_join, dict) else {}
    join_inner.update(section_concepts)
    arts.put_kv(
        "docs.section_concepts",
        {
            "ontology_version": version,
            "domain": domain,
            "updated_at": now,
            "sections": join_inner,
        },
    )
    arts.put_kv("kg.page_versions", page_versions)
    arts.put_kv(
        f"kg.relation_facts.{domain}",
        {"domain": domain, "updated_at": now, "facts": all_relation_facts},
    )

    unk_written = 0
    repo_id = semantic_repository_id(domain, "vocabulary")
    seen_unk: set[str] = set()
    for u in unknowns[:100]:
        n = normalize_label(u["label"])
        if n in seen_unk or n in gazetteer:
            continue
        seen_unk.add(n)
        sig = signature(domain, "concept", u["label"], layer="vocabulary")
        arts.append_proposal(
            repo_id,
            {
                "candidate_id": sig,
                "domain": domain,
                "layer": "vocabulary",
                "kind": "concept",
                "label": u["label"],
                "pref_label": u["label"],
                "normalized_label": n,
                "signature": sig,
                "status": "proposed",
                "source": "kg_extraction",
                "proposed_by": "kg_extraction",
                "confidence": 0.35,
                "evidence": [
                    {
                        "page_id": u["page_id"],
                        "section_key": u["section_key"],
                        "quote": u["quote"],
                        "quote_hash": quote_hash(u["quote"]),
                    }
                ],
                "created_at": now,
                "updated_at": now,
            },
        )
        unk_written += 1

    register_domain(arts, domain)
    return {
        "status": "ok",
        "domain": domain,
        "mode": mode,
        "ontology_version": version,
        "pages_processed": pages_processed,
        "facts_written": facts_written,
        "relations_written": len(all_relation_facts),
        "graph_written": graph_written,
        "sections_tagged": len(section_concepts),
        "unknowns_proposed": unk_written,
        "quarantined": quarantined,
        "graph_errors": graph_errors,
        "pages": page_reports,
    }
