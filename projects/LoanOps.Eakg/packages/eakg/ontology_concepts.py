"""SOP → ontology concept annotation + concept embeddings (ADR-035 Phase 3).

Two manual, non-cascaded pipelines:

``run_sop_to_ontology_concepts``
    Reads the **active, approved** ontology release for a domain and matches
    its concept labels/synonyms against crawled SOP sections. For each section
    it builds a small RDF graph (``DocSection --mentionsConcept--> BusinessConcept``
    carrying confidence, ontologyVersion, and an ``evidenceQuoteHash`` — the hash
    of the matched span, never the quote text), SHACL-validates it per section
    (quarantining any section whose graph fails), optionally uploads the passing
    union to GraphDB (named graph ``sop_concepts_<domain>``), and writes a
    ``docs.section_concepts`` KV join table keyed by ``section_key``.

    It is strictly read-only with respect to the governed ontology: it only ever
    reads ``approved`` candidates from the active release and **never** reads
    pending/rejected proposal candidates.

``run_ontology_to_concept_embeddings``
    Embeds ``label + definition + synonyms`` for every approved concept across
    one or more domains into the vector namespace ``ontology_concepts``. Those
    vectors are a query-time *hint* source only — never a citation source.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from packages.capability_kg.ontology import DEFAULT_NAMESPACE, loanops_ns
from packages.capability_kg.shacl_validate import validate_graph
from packages.common.providers.factory import (
    get_embedding_provider,
    get_vector_store_provider,
)
from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.ontology_discovery import _load_sections
from packages.eakg.ontology_state import normalize_label, quote_hash, signature

ONTOLOGY_CONCEPTS_NAMESPACE = "ontology_concepts"
SECTION_CONCEPTS_KV = "docs.section_concepts"

_LABEL_CONFIDENCE = 1.0
_SYNONYM_CONFIDENCE = 0.9
_MIN_TERM_LEN = 3


@dataclass
class _Concept:
    """One approved concept with its matchable terms + capability hints."""

    concept_id: str
    label: str
    definition: str
    synonyms: list[str] = field(default_factory=list)
    capability_ids: list[str] = field(default_factory=list)

    def terms(self) -> list[tuple[str, float]]:
        out: list[tuple[str, float]] = [(self.label, _LABEL_CONFIDENCE)]
        for syn in self.synonyms:
            out.append((syn, _SYNONYM_CONFIDENCE))
        return out


# ---------------------------------------------------------------------------
# Release loading (approved concepts only)
# ---------------------------------------------------------------------------
def _active_release(
    arts: AbstractEakgArtifactStore, domain: str
) -> tuple[str | None, dict[str, Any] | None]:
    pointer = arts.get_kv(f"ontology.active.{domain}")
    if not isinstance(pointer, dict) or not pointer.get("version"):
        return None, None
    version = str(pointer["version"])
    release = arts.get_kv(f"ontology.release.{domain}.{version}")
    return version, release if isinstance(release, dict) else None


def _verify_manifest(release: dict[str, Any]) -> bool | None:
    """Verify ``manifest.sha256`` when present; ``None`` when absent."""
    declared = release.get("sha256") or (
        release.get("manifest", {}) if isinstance(release.get("manifest"), dict) else {}
    ).get("sha256")
    if not declared:
        return None
    candidates = release.get("candidates") or []
    blob = repr(candidates).encode("utf-8")
    return hashlib.sha256(blob).hexdigest() == str(declared)


def _approved_concepts(release: dict[str, Any], domain: str) -> list[_Concept]:
    """Extract approved concepts (+ synonyms) from a release manifest.

    Only ``approved``/``modified`` candidates participate — a release manifest
    already contains the staged (approved) set, but we defend against stray
    rows by filtering on status when present.
    """
    rows = [c for c in (release.get("candidates") or []) if isinstance(c, dict)]

    def _is_live(c: dict[str, Any]) -> bool:
        status = str(c.get("status") or "approved")
        return status in {"approved", "modified"}

    concepts: dict[str, _Concept] = {}
    by_norm: dict[str, _Concept] = {}
    for c in rows:
        if c.get("kind") != "concept" or not _is_live(c):
            continue
        label = str(c.get("label") or "").strip()
        if not label:
            continue
        cid = str(c.get("candidate_id") or c.get("signature") or signature(domain, "concept", label))
        definition = str(
            c.get("definition")
            or c.get("comment")
            or f"{label} ({domain} ontology concept)"
        ).strip()
        syns = [str(s) for s in (c.get("synonyms") or []) if str(s).strip()]
        caps = [str(x) for x in (c.get("capability_ids") or []) if str(x).strip()]
        concept = _Concept(cid, label, definition, syns, caps)
        concepts[cid] = concept
        by_norm[normalize_label(label)] = concept

    # Fold synonym_add candidates into their target concept's synonym list.
    for c in rows:
        if c.get("kind") != "synonym_add" or not _is_live(c):
            continue
        term, target_norm = _parse_synonym(str(c.get("label") or ""))
        if not term:
            continue
        target = by_norm.get(target_norm) if target_norm else None
        if target is None and len(by_norm) == 1:
            target = next(iter(by_norm.values()))
        if target is not None and term not in target.synonyms:
            target.synonyms.append(term)

    return list(concepts.values())


def _parse_synonym(label: str) -> tuple[str, str]:
    """Split a ``"term (syn: concept)"`` synonym_add label into (term, norm_concept)."""
    text = label.strip()
    marker = "(syn:"
    if marker in text:
        term, _, rest = text.partition(marker)
        concept = rest.rstrip(")").strip()
        return term.strip(), normalize_label(concept)
    return text, ""


# ---------------------------------------------------------------------------
# Core-only concepts (no release): structural headings
# ---------------------------------------------------------------------------
def _heading_concept(domain: str, section: dict[str, Any]) -> _Concept | None:
    title = str(section.get("title") or "").strip()
    if not title or title == "_preamble" or len(title) < _MIN_TERM_LEN:
        return None
    cid = signature(domain, "concept", title)
    return _Concept(cid, title, f"{title} ({domain} section heading)", [], [])


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------
def _match_section(
    section: dict[str, Any], concepts: list[_Concept]
) -> list[tuple[_Concept, float, str]]:
    """Return ``(concept, confidence, matched_span)`` for every concept whose
    label/synonym occurs (case-insensitively) in the section text."""
    text = str(section.get("text") or "")
    lower = text.lower()
    matches: list[tuple[_Concept, float, str]] = []
    for concept in concepts:
        best: tuple[float, str] | None = None
        for term, conf in concept.terms():
            t = term.strip()
            if len(t) < _MIN_TERM_LEN:
                continue
            idx = lower.find(t.lower())
            if idx < 0:
                continue
            span = text[idx : idx + len(t)]
            if best is None or conf > best[0]:
                best = (conf, span)
        if best is not None:
            matches.append((concept, best[0], best[1]))
    return matches


# ---------------------------------------------------------------------------
# Per-section RDF graph
# ---------------------------------------------------------------------------
def _build_section_graph(
    section: dict[str, Any],
    matches: list[tuple[_Concept, float, str]],
    *,
    version: str,
    namespace: str,
) -> Any:
    from rdflib import BNode, Graph, Literal, URIRef
    from rdflib.namespace import RDF, RDFS
    from rdflib.namespace import XSD

    ns = loanops_ns(namespace)
    g = Graph()
    g.bind("loanops", ns)

    section_key = str(section.get("section_key") or "")
    page_id = str(section.get("page_id") or "")
    section_iri = URIRef(ns[f"docsection/{_slug(section_key)}"])
    g.add((section_iri, RDF.type, URIRef(ns["DocSection"])))
    g.add((section_iri, URIRef(ns["sourcePageId"]), Literal(page_id)))
    if section_key:
        g.add((section_iri, RDFS.label, Literal(section_key)))

    for concept, confidence, span in matches:
        concept_iri = URIRef(ns[f"concept/{_slug(concept.label)}"])
        g.add((concept_iri, RDF.type, URIRef(ns["BusinessConcept"])))
        g.add((concept_iri, RDFS.label, Literal(concept.label)))
        g.add((concept_iri, RDFS.comment, Literal(concept.definition)))
        g.add((section_iri, URIRef(ns["mentionsConcept"]), concept_iri))

        mention = BNode()
        g.add((mention, RDF.type, URIRef(ns["ConceptRelationship"])))
        g.add((mention, URIRef(ns["relatedConcept"]), concept_iri))
        g.add((mention, URIRef(ns["derivedFrom"]), section_iri))
        g.add((mention, URIRef(ns["confidence"]), Literal(confidence, datatype=XSD.decimal)))
        g.add((mention, URIRef(ns["ontologyVersion"]), Literal(version)))
        # Hash of the matched span — never the verbatim quote text.
        g.add((mention, URIRef(ns["evidenceQuoteHash"]), Literal(quote_hash(span))))

    return g


def _slug(text: str) -> str:
    return normalize_label(text).replace(" ", "_") or "unnamed"


# ---------------------------------------------------------------------------
# Entrypoint 1 — sop_to_ontology_concepts
# ---------------------------------------------------------------------------
async def run_sop_to_ontology_concepts(params: dict[str, Any]) -> dict[str, Any]:
    domain = str(params.get("domain") or "escrow").strip()
    space_keys_raw = params.get("space_keys")
    space_keys = (
        [str(s) for s in space_keys_raw]
        if isinstance(space_keys_raw, list) and space_keys_raw
        else None
    )
    namespace = str(params.get("namespace") or DEFAULT_NAMESPACE)
    write_graph = bool(params.get("write_graph", True))

    arts: AbstractEakgArtifactStore = params.get("_arts") or get_eakg_artifact_store()
    arts.ensure_schema()

    version, release = _active_release(arts, domain)
    manifest_verified = _verify_manifest(release) if isinstance(release, dict) else None
    core_only = release is None
    release_version = version or "0.0.0-core"

    concepts: list[_Concept] = []
    if not core_only and isinstance(release, dict):
        concepts = _approved_concepts(release, domain)

    sections = _load_sections(arts, space_keys)
    if not sections:
        return {
            "status": "failed",
            "error": "no_sop_sections: run crawl_confluence_spaces first",
            "domain": domain,
            "sections_ok": 0,
            "sections_quarantined": 0,
        }

    section_concepts: dict[str, list[dict[str, Any]]] = {}
    quarantined: list[dict[str, Any]] = []
    passing_graphs: list[Any] = []
    sections_ok = 0
    sections_matched = 0

    for section in sections:
        section_key = str(section.get("section_key") or "")
        if core_only:
            heading = _heading_concept(domain, section)
            matches: list[tuple[_Concept, float, str]] = (
                [(heading, _LABEL_CONFIDENCE, str(section.get("title") or ""))]
                if heading is not None
                else []
            )
        else:
            matches = _match_section(section, concepts)

        if not matches:
            sections_ok += 1
            continue
        sections_matched += 1

        graph = _build_section_graph(
            section, matches, version=release_version, namespace=namespace
        )
        try:
            conforms, report = validate_graph(graph)
        except Exception as exc:  # noqa: BLE001 — a broken graph is a quarantine, not a crash
            conforms, report = False, f"validation_error: {exc}"

        if not conforms:
            quarantined.append(
                {"section_key": section_key, "report": str(report)[:500]}
            )
            continue

        passing_graphs.append(graph)
        section_concepts[section_key] = [
            {
                "concept_id": concept.concept_id,
                "confidence": round(confidence, 3),
                "capability_ids": list(concept.capability_ids),
            }
            for concept, confidence, _span in matches
        ]
        sections_ok += 1

    # Soft-skip GraphDB write when unavailable / not configured.
    graph_written = False
    graph_skip_reason: str | None = None
    if write_graph and passing_graphs:
        graph_written, graph_skip_reason = await _upload_concept_graph(
            params.get("_graph_store"),
            passing_graphs,
            domain=domain,
            namespace=namespace,
        )

    arts.put_kv(
        SECTION_CONCEPTS_KV,
        {
            "domain": domain,
            "version": release_version,
            "updated_at": utc_now_iso(),
            "sections": section_concepts,
        },
    )

    status = "partial" if (quarantined or manifest_verified is False) else "ok"
    return {
        "status": status,
        "domain": domain,
        "version": release_version,
        "core_only": core_only,
        "manifest_verified": manifest_verified,
        "sections_total": len(sections),
        "sections_matched": sections_matched,
        "sections_ok": sections_ok,
        "sections_quarantined": len(quarantined),
        "quarantined": quarantined[:50],
        "section_keys_written": len(section_concepts),
        "graph_written": graph_written,
        "graph_skip_reason": graph_skip_reason,
    }


async def _upload_concept_graph(
    injected: Any,
    graphs: list[Any],
    *,
    domain: str,
    namespace: str,
) -> tuple[bool, str | None]:
    from rdflib import Graph

    combined = Graph()
    for g in graphs:
        for triple in g:
            combined.add(triple)

    try:
        store = injected
        if store is None:
            from packages.common.providers.factory import get_graph_store

            store = get_graph_store()
        from packages.eakg.graph_upload import upload_graph

        await upload_graph(
            store, f"sop_concepts_{domain}", combined, namespace=namespace
        )
        return True, None
    except Exception as exc:  # noqa: BLE001 — soft-skip when GraphDB not configured
        return False, f"graph_store_unavailable: {str(exc)[:200]}"


# ---------------------------------------------------------------------------
# Entrypoint 2 — ontology_to_concept_embeddings
# ---------------------------------------------------------------------------
async def run_ontology_to_concept_embeddings(params: dict[str, Any]) -> dict[str, Any]:
    arts: AbstractEakgArtifactStore = params.get("_arts") or get_eakg_artifact_store()
    arts.ensure_schema()

    domains_raw = params.get("domains")
    if isinstance(domains_raw, list) and domains_raw:
        domains = [str(d) for d in domains_raw]
    elif params.get("domain"):
        domains = [str(params["domain"])]
    else:
        from packages.eakg.ontology_review import list_domains

        domains = list_domains(arts)
    if not domains:
        return {"status": "ok", "domains": [], "concepts_embedded": 0}

    from packages.common.providers.vector_store import VectorDocument

    collected: list[tuple[str, _Concept, str]] = []  # (domain, concept, version)
    for domain in domains:
        version, release = _active_release(arts, domain)
        if not isinstance(release, dict):
            continue
        for concept in _approved_concepts(release, domain):
            collected.append((domain, concept, version or "0.0.0"))

    if not collected:
        return {"status": "ok", "domains": domains, "concepts_embedded": 0}

    embedder = params.get("_embedding") or get_embedding_provider()
    store = params.get("_vector_store") or get_vector_store_provider()

    texts = [_concept_embed_text(c) for _d, c, _v in collected]
    results = await embedder.embed_batch(texts)
    dims = len(results[0].vector) if results and results[0].vector else 0
    if dims:
        await store.ensure_namespace(ONTOLOGY_CONCEPTS_NAMESPACE, dims)

    docs = [
        VectorDocument(
            id=concept.concept_id,
            embedding=list(emb.vector),
            metadata={
                "concept_id": concept.concept_id,
                "label": concept.label,
                "domain": domain,
                "ontology_version": version,
                "capability_ids": list(concept.capability_ids),
            },
            text=_concept_embed_text(concept),
        )
        for (domain, concept, version), emb in zip(collected, results, strict=True)
    ]
    await store.upsert(docs, namespace=ONTOLOGY_CONCEPTS_NAMESPACE)

    return {
        "status": "ok",
        "domains": domains,
        "concepts_embedded": len(docs),
        "namespace": ONTOLOGY_CONCEPTS_NAMESPACE,
    }


def _concept_embed_text(concept: _Concept) -> str:
    parts = [concept.label, concept.definition]
    if concept.synonyms:
        parts.append("synonyms: " + ", ".join(concept.synonyms))
    return ". ".join(p for p in parts if p)
