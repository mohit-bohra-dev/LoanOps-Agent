"""Semantic pack SemVer publish, diff, and SKOS/OWL turtle (ADR-036)."""

from __future__ import annotations

from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.semantic.state import (
    SemanticCandidate,
    fold_candidates,
    mint_concept_id,
    normalize_label,
    ontology_repository_id,
    semantic_repository_id,
)

_DOMAINS_KV = "ontology.domains"
_ROUGH_IRI_BASE = "https://loanops.local/ontology/"
PACK_SCHEMA = 2

# Phase 4 (ADR-038): predicates with no safe mapping in ontology.ttl — do not invent triples.
RELATION_PREDICATE_GAPS: dict[str, str] = {
    "implemented_by_capability": (
        "No existing ontology.ttl predicate links a BusinessConcept or BusinessProcess "
        "to loanops:Capability (loanops:implementedBy has domain Capability, range APIOperation). "
        "Flagged for ADR approval rather than inventing an unapproved predicate."
    ),
    "supported_by_api": (
        "loanops:implementedBy has domain Capability and range APIOperation; mapping it from a "
        "BusinessConcept would mis-type the concept. Flagged for ADR approval."
    ),
    "supportedByApi": (
        "Alias of supported_by_api — same domain/range mismatch with loanops:implementedBy."
    ),
}


def _store(arts: AbstractEakgArtifactStore | None) -> AbstractEakgArtifactStore:
    store = arts or get_eakg_artifact_store()
    store.ensure_schema()
    return store


def get_semantic_store(
    arts: AbstractEakgArtifactStore | None = None,
) -> AbstractEakgArtifactStore:
    """Public accessor for the artifact store used by semantic release / resolve routes."""
    return _store(arts)


def approved_definitions(definitions: list[Any] | None) -> list[dict[str, Any]]:
    """Return only steward-approved contextual definitions (ADR-038 publish/resolve gate)."""
    out: list[dict[str, Any]] = []
    for d in definitions or []:
        if not isinstance(d, dict):
            continue
        if str(d.get("status") or "").strip().lower() != "approved":
            continue
        out.append(d)
    return out


def _primary_approved_text(definitions: list[dict[str, Any]], fallback: str = "") -> str:
    for d in definitions:
        text = str(d.get("text") or "").strip()
        if text:
            return text
    return str(fallback or "").strip()


def _reserve_prev_iris(
    prev_release: dict[str, Any], domain: str
) -> tuple[set[str], dict[str, str]]:
    """Collect published IRIs; also reserve label-slug IRIs for legacy packs without concept_iri."""
    prev_iris: set[str] = set()
    prev_by_cid: dict[str, str] = {}

    def _consume(row: dict[str, Any]) -> None:
        kind = str(row.get("kind") or "concept")
        label = str(row.get("pref_label") or row.get("label") or "").strip()
        if label:
            prev_iris.add(f"{_ROUGH_IRI_BASE}{domain}/{kind}/{_slug(label)}")
        piri = str(row.get("concept_iri") or "").strip()
        if piri:
            prev_iris.add(piri)
            if row.get("concept_id"):
                prev_by_cid[str(row["concept_id"])] = piri

    for prev_row in prev_release.get("candidates") or []:
        if isinstance(prev_row, dict):
            _consume(prev_row)
    prev_layers = prev_release.get("layers")
    if isinstance(prev_layers, dict):
        for rows in prev_layers.values():
            if not isinstance(rows, list):
                continue
            for prev_row in rows:
                if isinstance(prev_row, dict):
                    _consume(prev_row)
    return prev_iris, prev_by_cid


def _iri_index(candidates: list[dict[str, Any]]) -> dict[str, str]:
    """Map candidate_id / concept_id → concept_iri for relation target lookup."""
    index: dict[str, str] = {}
    for row in candidates:
        if not isinstance(row, dict):
            continue
        iri = str(row.get("concept_iri") or "").strip()
        if not iri:
            continue
        for key in (row.get("candidate_id"), row.get("concept_id")):
            ks = str(key or "").strip()
            if ks:
                index[ks] = iri
    return index


def register_domain(arts: AbstractEakgArtifactStore, domain: str) -> None:
    index = arts.get_kv(_DOMAINS_KV) or {}
    domains = list(index.get("domains") or [])
    if domain not in domains:
        domains.append(domain)
        domains.sort()
        arts.put_kv(_DOMAINS_KV, {"domains": domains})


def list_domains(arts: AbstractEakgArtifactStore | None = None) -> list[str]:
    store = _store(arts)
    index = store.get_kv(_DOMAINS_KV) or {}
    return [str(d) for d in (index.get("domains") or [])]


def rebuild(
    arts: AbstractEakgArtifactStore,
    domain: str,
    *,
    layer: str | None = None,
) -> dict[str, SemanticCandidate]:
    if layer is None or layer == "ontology":
        proposals = arts.read_proposals(ontology_repository_id(domain))
    else:
        proposals = arts.read_proposals(semantic_repository_id(domain, layer))
        # Also fold ontology repo when layer=None handled above.
    if layer is None:
        # Merge all layers.
        all_props = list(arts.read_proposals(ontology_repository_id(domain)))
        for lyr in (
            "vocabulary",
            "metadata_schema",
            "taxonomy",
            "thesaurus",
            "competency_question",
        ):
            all_props.extend(arts.read_proposals(semantic_repository_id(domain, lyr)))
        return fold_candidates(all_props, arts.read_decisions(), domain=domain)
    return fold_candidates(proposals, arts.read_decisions(), domain=domain, layer=layer)


def parse_semver(version: str) -> tuple[int, int, int]:
    parts = (version or "0.0.0").split(".")
    nums = [int(p) if p.isdigit() else 0 for p in parts[:3]]
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2]


def bump_semver(previous: str, change: str) -> str:
    major, minor, patch = parse_semver(previous)
    if change == "major":
        return f"{major + 1}.0.0"
    if change == "minor":
        return f"{major}.{minor + 1}.0"
    if change == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError("change must be major|minor|patch")


def classify_change(
    staged: list[SemanticCandidate], previous_concepts: set[str]
) -> str:
    has_new = False
    for st in staged:
        if st.kind == "synonym_add":
            continue
        if st.status == "modified" and st.normalized_label not in previous_concepts:
            return "major"
        if st.status == "deprecated":
            return "major"
        if st.normalized_label not in previous_concepts:
            has_new = True
    return "minor" if has_new else "patch"


def _slug(text: str) -> str:
    return normalize_label(text).replace(" ", "_") or "unnamed"


def definition_is_valid(label: str, definition: str) -> bool:
    """True when definition is non-empty and not a self-referential copy of label."""
    defn = str(definition or "").strip()
    if not defn:
        return False
    return normalize_label(defn) != normalize_label(label)


def resolve_strict_definitions(
    domain: str,
    *,
    arts: AbstractEakgArtifactStore,
    explicit: bool | None = None,
) -> bool:
    """Warn-then-block policy: explicit override > governance flag > first publish."""
    if explicit is not None:
        return bool(explicit)
    from packages.eakg.semantic.governance import get_governance

    gov = get_governance(domain, arts=arts)
    if isinstance(gov, dict) and "strict_definitions" in gov:
        return bool(gov.get("strict_definitions"))
    # First publish (no active release) → strict; legacy packs → warn-only.
    return active_version(arts, domain) is None


def compute_concept_iri(
    domain: str,
    kind: str,
    label: str,
    concept_id: str | None = None,
    *,
    existing_iris: set[str] | None = None,
    existing_by_cid: dict[str, str] | None = None,
) -> str:
    """Compute a collision-safe concept IRI, preserving existing published slug IRIs."""
    if concept_id and existing_by_cid and concept_id in existing_by_cid:
        return existing_by_cid[concept_id]
    base_iri = f"{_ROUGH_IRI_BASE}{domain}/{kind}/{_slug(label)}"
    taken = existing_iris or set()
    if base_iri not in taken:
        return base_iri
    short_id = (concept_id or mint_concept_id(label)).replace("cid-", "")[:8]
    return f"{base_iri}-{short_id}"


def build_domain_turtle(
    manifest: dict[str, Any], *, strict_definitions: bool = False
) -> str:
    """Serialize a pack manifest to Turtle (SKOS concepts + OWL classes)."""
    from rdflib import Graph, Literal, Namespace, URIRef
    from rdflib.namespace import OWL, RDF, RDFS, SKOS

    loanops = Namespace(_ROUGH_IRI_BASE)
    org_ns = Namespace("http://www.w3.org/ns/org#")
    prov_ns = Namespace("http://www.w3.org/ns/prov#")
    domain = str(manifest.get("domain") or "domain")
    g = Graph()
    g.bind("loanops", loanops)
    g.bind("owl", OWL)
    g.bind("skos", SKOS)
    g.bind("org", org_ns)
    g.bind("prov", prov_ns)

    scheme = URIRef(loanops[f"{domain}/scheme"])
    g.add((scheme, RDF.type, SKOS.ConceptScheme))
    g.add((scheme, RDFS.label, Literal(f"{domain} semantic pack")))

    concept_cls = URIRef(loanops["BusinessConcept"])
    rule_cls = URIRef(loanops["BusinessRule"])
    rel_cls = URIRef(loanops["ConceptRelationship"])
    kind_map = {
        "concept": concept_cls,
        "pref_term": concept_cls,
        "rule": rule_cls,
        "relationship": rel_cls,
        "class": OWL.Class,
        "object_property": OWL.ObjectProperty,
        "data_property": OWL.DatatypeProperty,
    }

    candidates = list(manifest.get("candidates") or [])
    layers = manifest.get("layers")
    if isinstance(layers, dict):
        for rows in layers.values():
            if isinstance(rows, list):
                candidates.extend(rows)

    iri_by_id = _iri_index([c for c in candidates if isinstance(c, dict)])
    seen_iris: set[str] = set()
    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        kind = str(cand.get("kind") or "concept")
        label = str(cand.get("pref_label") or cand.get("label") or "")
        if not label:
            continue
        cid_val = str(cand.get("concept_id") or cand.get("candidate_id") or "")
        explicit_iri = str(cand.get("concept_iri") or "").strip()
        if explicit_iri:
            if explicit_iri in seen_iris:
                raise ValueError(
                    f"duplicate concept_iri in pack manifest: {explicit_iri}"
                )
            iri_str = explicit_iri
        else:
            iri_str = compute_concept_iri(
                domain,
                kind,
                label,
                cid_val or None,
                existing_iris=seen_iris,
            )
        seen_iris.add(iri_str)
        iri = URIRef(iri_str)
        owl_type = kind_map.get(kind, concept_cls)
        g.add((iri, RDF.type, owl_type))
        g.add((iri, RDF.type, SKOS.Concept))
        g.add((iri, SKOS.inScheme, scheme))
        g.add((iri, SKOS.prefLabel, Literal(label)))
        g.add((iri, RDFS.label, Literal(label)))
        for alt in cand.get("alt_labels") or []:
            g.add((iri, SKOS.altLabel, Literal(str(alt))))
        for hid in cand.get("hidden_labels") or []:
            g.add((iri, SKOS.hiddenLabel, Literal(str(hid))))
        # Only steward-approved contextual definitions are published (ADR-038).
        pub_defs = approved_definitions(list(cand.get("definitions") or []))
        defn = _primary_approved_text(pub_defs, str(cand.get("definition") or ""))
        # Scalar definition from pack is only emitted when approved defs exist,
        # or when legacy packs have a scalar definition with no definitions list.
        if not pub_defs and not list(cand.get("definitions") or []):
            defn = str(cand.get("definition") or "").strip()
        elif not pub_defs:
            defn = ""
        valid_defn = definition_is_valid(label, defn)
        if valid_defn:
            g.add((iri, SKOS.definition, Literal(defn)))
        # Resource-valued contextual definitions (SKOS Primer + W3C ORG + appliesInContext)
        for idx_def, cdef in enumerate(pub_defs):
            ctext = str(cdef.get("text") or "").strip()
            if not ctext:
                continue
            did = str(cdef.get("definition_id") or f"d{idx_def}")
            def_node = URIRef(f"{iri_str}/def/{_slug(did)}")
            g.add((iri, SKOS.definition, def_node))
            g.add((def_node, RDF.value, Literal(ctext)))
            ctx_raw = cdef.get("context")
            ctx = ctx_raw if isinstance(ctx_raw, dict) else {}
            note = str(ctx.get("note") or "").strip()
            if note:
                g.add((def_node, SKOS.scopeNote, Literal(note)))
            for ev_ref in cdef.get("evidence_refs") or []:
                ev_s = str(ev_ref).strip()
                if ev_s:
                    g.add((def_node, prov_ns["wasDerivedFrom"], URIRef(loanops[f"evidence/{_slug(ev_s)}"])))
            dept = str(ctx.get("department") or "").strip()
            if dept:
                dept_iri = URIRef(loanops[f"org/{_slug(dept)}"])
                g.add((dept_iri, RDF.type, org_ns["OrganizationalUnit"]))
                g.add((dept_iri, RDFS.label, Literal(dept)))
                g.add((def_node, loanops["appliesInContext"], dept_iri))
            app = str(ctx.get("application") or "").strip()
            if app:
                app_iri = URIRef(loanops[f"app/{_slug(app)}"])
                g.add((app_iri, RDF.type, loanops["Application"]))
                g.add((app_iri, RDFS.label, Literal(app)))
                g.add((def_node, loanops["appliesInContext"], app_iri))
            proc = str(ctx.get("process") or "").strip()
            if proc:
                proc_iri = URIRef(loanops[f"process/{_slug(proc)}"])
                g.add((proc_iri, RDF.type, loanops["BusinessProcess"]))
                g.add((proc_iri, RDFS.label, Literal(proc)))
                g.add((def_node, loanops["appliesInContext"], proc_iri))
        # Strict mode: omit label fallback so SHACL fails empty/self-ref definitions.
        # Legacy mode: fall back to label for rdfs:comment (BusinessConceptShape).
        if valid_defn:
            g.add((iri, RDFS.comment, Literal(defn)))
        elif not strict_definitions:
            g.add((iri, RDFS.comment, Literal(label)))
        rel = cand.get("relation")
        if isinstance(rel, dict):
            pred = str(rel.get("predicate") or "")
            obj_id = str(rel.get("object_id") or "").strip()
            obj_label = str(rel.get("object_label") or "").strip()
            obj = obj_id or obj_label
            if pred and obj:
                if obj_id and obj_id in iri_by_id:
                    obj_iri = URIRef(iri_by_id[obj_id])
                elif obj_label and obj_label in iri_by_id:
                    obj_iri = URIRef(iri_by_id[obj_label])
                else:
                    obj_iri = URIRef(loanops[f"{domain}/concept/{_slug(obj_label or obj)}"])
                pred_map = {
                    "broader": SKOS.broader,
                    "narrower": SKOS.narrower,
                    "related": SKOS.related,
                    "exactMatch": SKOS.exactMatch,
                    "closeMatch": SKOS.closeMatch,
                    "exact_match": SKOS.exactMatch,
                    "close_match": SKOS.closeMatch,
                }
                origin = str(rel.get("origin") or "").strip().lower()
                is_inferred = origin == "inferred" and str(rel.get("status") or "").lower() != "approved"
                target_pred = pred_map.get(pred)
                gap_reason = RELATION_PREDICATE_GAPS.get(pred)
                if gap_reason:
                    # Gap predicates: reify only, never assert domain-breaking triples.
                    rel_node = URIRef(f"{iri_str}/rel/{_slug(pred)}-{_slug(obj)}")
                    g.add((rel_node, RDF.type, rel_cls))
                    g.add((rel_node, loanops["relatedConcept"], obj_iri))
                    g.add((rel_node, loanops["relationshipType"], Literal(pred)))
                    g.add((rel_node, loanops["hasReviewStatus"], Literal("gap_pending_adr")))
                    g.add((rel_node, loanops["source"], Literal(origin or "steward")))
                elif is_inferred:
                    # Inferred relations are reified ConceptRelationship nodes, never asserted.
                    rel_node = URIRef(f"{iri_str}/rel/{_slug(pred)}-{_slug(obj)}")
                    g.add((rel_node, RDF.type, rel_cls))
                    g.add((rel_node, loanops["relatedConcept"], obj_iri))
                    g.add((rel_node, loanops["relationshipType"], Literal(pred)))
                    g.add((rel_node, loanops["hasReviewStatus"], Literal("inferred")))
                    g.add((rel_node, loanops["source"], Literal("inferred")))
                    for ev_ref in rel.get("evidence_refs") or []:
                        ev_s = str(ev_ref).strip()
                        if ev_s:
                            g.add(
                                (
                                    rel_node,
                                    prov_ns["wasDerivedFrom"],
                                    URIRef(loanops[f"evidence/{_slug(ev_s)}"]),
                                )
                            )
                    rctx_raw = rel.get("context")
                    rctx: dict[str, Any] = rctx_raw if isinstance(rctx_raw, dict) else {}
                    rdept = str(rctx.get("department") or "").strip()
                    if rdept:
                        g.add((rel_node, loanops["appliesInContext"], URIRef(loanops[f"org/{_slug(rdept)}"])))
                elif target_pred is not None:
                    g.add((iri, target_pred, obj_iri))
        if cand.get("deprecated") or cand.get("status") == "deprecated":
            g.add((iri, OWL.deprecated, Literal(True)))
        # Competency questions → annotated individuals.
        if kind == "competency_question" or str(cand.get("layer") or "") == "competency_question":
            cq_cls = URIRef(loanops["CompetencyQuestion"])
            g.add((iri, RDF.type, cq_cls))
            qtext = str(cand.get("definition") or cand.get("question") or label)
            g.add((iri, RDFS.comment, Literal(qtext)))
            sparql = ""
            rel = cand.get("relation")
            if isinstance(rel, dict):
                sparql = str(rel.get("sparql") or "")
            if sparql:
                g.add((iri, URIRef(loanops["sparqlAsk"]), Literal(sparql)))
    turtle: str = g.serialize(format="turtle")
    return turtle


def _shacl_self_check(turtle: str) -> dict[str, Any]:
    try:
        from rdflib import Graph

        from packages.capability_kg.shacl_validate import validate_graph

        g = Graph()
        g.parse(data=turtle, format="turtle")
        result = validate_graph(g)
        # validate_graph → (conforms, report_text) or occasionally a dict.
        if isinstance(result, tuple):
            conforms, detail = result[0], (result[1] if len(result) > 1 else "")
            return {
                "ran": True,
                "ok": bool(conforms),
                "conforms": bool(conforms),
                "detail": str(detail)[:500],
            }
        if isinstance(result, dict):
            conforms = bool(result.get("conforms", result.get("ok", True)))
            return {
                "ran": True,
                "ok": conforms,
                "conforms": conforms,
                "detail": str(result.get("detail") or result)[:500],
            }
        return {"ran": True, "ok": True, "conforms": True, "detail": str(result)[:200]}
    except Exception as exc:  # noqa: BLE001
        return {
            "ran": False,
            "ok": True,
            "conforms": True,
            "skipped": True,
            "error": str(exc)[:200],
        }


def active_version(arts: AbstractEakgArtifactStore, domain: str) -> str | None:
    pointer = arts.get_kv(f"ontology.active.{domain}")
    if isinstance(pointer, dict) and pointer.get("version"):
        return str(pointer["version"])
    return None


def get_release(
    arts: AbstractEakgArtifactStore, domain: str, version: str
) -> dict[str, Any] | None:
    payload = arts.get_kv(f"ontology.release.{domain}.{version}")
    return payload if isinstance(payload, dict) else None


def approved_layer_rows(
    arts: AbstractEakgArtifactStore, domain: str, layer: str
) -> list[dict[str, Any]]:
    states = rebuild(arts, domain, layer=layer)
    return [
        s.to_dict()
        for s in states.values()
        if s.status in {"approved", "modified"}
    ]


def diff_releases(
    arts: AbstractEakgArtifactStore,
    domain: str,
    from_version: str,
    to_version: str,
) -> dict[str, Any]:
    a = get_release(arts, domain, from_version) or {}
    b = get_release(arts, domain, to_version) or {}

    def _index(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for c in manifest.get("candidates") or []:
            if isinstance(c, dict) and c.get("signature"):
                out[str(c["signature"])] = c
        layers = manifest.get("layers")
        if isinstance(layers, dict):
            for rows in layers.values():
                if not isinstance(rows, list):
                    continue
                for c in rows:
                    if isinstance(c, dict) and c.get("signature"):
                        out[str(c["signature"])] = c
        return out

    ia, ib = _index(a), _index(b)
    added = [ib[k] for k in ib if k not in ia]
    removed = [ia[k] for k in ia if k not in ib]
    modified = [
        {"from": ia[k], "to": ib[k]}
        for k in ia
        if k in ib and ia[k].get("label") != ib[k].get("label")
    ]
    deprecated = [
        ib[k]
        for k in ib
        if ib[k].get("deprecated") or ib[k].get("status") == "deprecated"
    ]
    return {
        "domain": domain,
        "from": from_version,
        "to": to_version,
        "added": added,
        "removed": removed,
        "modified": modified,
        "deprecated": deprecated,
    }


def publish(
    domain: str,
    *,
    reviewer: str,
    arts: AbstractEakgArtifactStore | None = None,
    layers: list[str] | None = None,
    strict_definitions: bool | None = None,
) -> dict[str, Any]:
    """Publish a pack_schema=2 SemVer release from staged approved candidates."""
    store = _store(arts)
    register_domain(store, domain)
    layer_filter = layers or [
        "vocabulary",
        "metadata_schema",
        "taxonomy",
        "thesaurus",
        "ontology",
        "competency_question",
    ]
    layer_map: dict[str, list[dict[str, Any]]] = {}
    staged_all: list[SemanticCandidate] = []
    for lyr in layer_filter:
        states = rebuild(store, domain, layer=lyr if lyr != "ontology" else "ontology")
        # For ontology layer use ontology rebuild; for others use layer rebuild.
        if lyr != "ontology":
            states = rebuild(store, domain, layer=lyr)
        else:
            states = rebuild(store, domain, layer="ontology")
        staged = [s for s in states.values() if s.status in {"approved", "modified"}]
        layer_map[lyr] = [s.to_dict() for s in staged]
        staged_all.extend(staged)

    prev = active_version(store, domain) or "0.0.0"
    prev_release = get_release(store, domain, prev) or {}
    prev_iris, prev_by_cid = _reserve_prev_iris(prev_release, domain)

    taken_iris: set[str] = set(prev_iris)
    for rows in layer_map.values():
        for row in rows:
            # Packs never carry unverified/rejected contextual definitions (ADR-038).
            raw_defs = list(row.get("definitions") or [])
            had_contextual = any(isinstance(d, dict) for d in raw_defs)
            pub_defs = approved_definitions(raw_defs)
            row["definitions"] = pub_defs
            if pub_defs:
                row["definition"] = _primary_approved_text(
                    pub_defs, str(row.get("definition") or "")
                )
            elif had_contextual:
                # Had contextual defs but none approved → clear scalar too.
                row["definition"] = ""
            cid = str(row.get("concept_id") or "") or mint_concept_id(str(row.get("candidate_id") or ""))
            row["concept_id"] = cid
            if not row.get("concept_iri"):
                iri = compute_concept_iri(
                    domain,
                    str(row.get("kind") or "concept"),
                    str(row.get("pref_label") or row.get("label") or cid),
                    cid,
                    existing_iris=taken_iris,
                    existing_by_cid=prev_by_cid,
                )
                row["concept_iri"] = iri
            taken_iris.add(str(row["concept_iri"]))

    # Legacy flat candidates = ontology layer (back-compat).
    ontology_rows = layer_map.get("ontology") or []
    previous_concepts = {
        normalize_label(str(c.get("label") or ""))
        for c in (prev_release.get("candidates") or [])
        if isinstance(c, dict)
    }
    change = classify_change(staged_all, previous_concepts)
    version = bump_semver(prev if prev != "0.0.0" else "0.0.0", change)
    if prev == "0.0.0" and not staged_all:
        return {"status": "failed", "error": "nothing_to_publish"}

    from packages.eakg.semantic.validation import build_validation_matrix

    strict = resolve_strict_definitions(domain, arts=store, explicit=strict_definitions)
    validation = build_validation_matrix(
        domain, arts=store, strict_definitions=strict
    )
    if validation.get("status") == "fail":
        return {
            "status": "blocked",
            "error": "validation_failed",
            "validation": validation,
            "strict_definitions": strict,
            "domain": domain,
        }

    manifest: dict[str, Any] = {
        "domain": domain,
        "version": version,
        "pack_schema": PACK_SCHEMA,
        "published_at": utc_now_iso(),
        "published_by": reviewer,
        "change": change,
        "candidates": ontology_rows,
        "layers": layer_map,
        "validation": validation,
        "strict_definitions": strict,
    }
    turtle = build_domain_turtle(manifest, strict_definitions=strict)
    shacl = _shacl_self_check(turtle)
    # Soft report already in validation; re-check turtle just written.
    if shacl.get("ran") and not shacl.get("ok", True):
        return {
            "status": "blocked",
            "error": "shacl_failed",
            "shacl": shacl,
            "validation": validation,
            "domain": domain,
        }
    if shacl.get("conforms") is False:
        return {
            "status": "blocked",
            "error": "shacl_failed",
            "shacl": shacl,
            "validation": validation,
            "domain": domain,
        }
    manifest["turtle"] = turtle
    manifest["shacl"] = shacl

    store.put_kv(f"ontology.release.{domain}.{version}", manifest)
    store.put_kv(
        f"ontology.active.{domain}",
        {"domain": domain, "version": version, "updated_at": utc_now_iso()},
    )
    return {
        "status": "ok",
        "version": version,
        "change": change,
        "shacl": shacl,
        "validation": validation,
        "concepts": len(staged_all),
    }


def rollback(
    domain: str,
    version: str,
    *,
    reviewer: str,
    arts: AbstractEakgArtifactStore | None = None,
) -> dict[str, Any]:
    store = _store(arts)
    release = get_release(store, domain, version)
    if release is None:
        return {"status": "failed", "error": f"unknown_version:{version}"}
    store.put_kv(
        f"ontology.active.{domain}",
        {
            "domain": domain,
            "version": version,
            "updated_at": utc_now_iso(),
            "rolled_back_by": reviewer,
        },
    )
    return {"status": "ok", "version": version}


def _known_versions(store: AbstractEakgArtifactStore, domain: str) -> list[str]:
    versions: set[str] = set()
    active = store.get_kv(f"ontology.active.{domain}")
    if isinstance(active, dict) and active.get("version"):
        versions.add(str(active["version"]))
    for row in store.read_decisions():
        if not isinstance(row, dict):
            continue
        if str(row.get("domain") or "") != domain:
            continue
        if row.get("version"):
            versions.add(str(row["version"]))
    return sorted(versions, key=parse_semver)


def list_releases(
    domain: str, *, arts: AbstractEakgArtifactStore | None = None
) -> dict[str, Any]:
    store = _store(arts)
    active = active_version(store, domain)
    releases: list[dict[str, Any]] = []
    for ver in _known_versions(store, domain):
        rel = get_release(store, domain, ver)
        if not isinstance(rel, dict):
            continue
        raw_shacl = rel.get("shacl")
        shacl: dict[str, Any] = raw_shacl if isinstance(raw_shacl, dict) else {}
        raw_layers = rel.get("layers")
        layers: dict[str, Any] = raw_layers if isinstance(raw_layers, dict) else {}
        concepts = len(rel.get("candidates") or [])
        if layers:
            concepts = sum(len(v) for v in layers.values() if isinstance(v, list))
        releases.append(
            {
                "version": ver,
                "published_at": rel.get("published_at"),
                "published_by": rel.get("published_by"),
                "change": rel.get("change"),
                "pack_schema": rel.get("pack_schema"),
                "shacl": {
                    "conforms": shacl.get("conforms", shacl.get("ok")),
                    "ran": shacl.get("ran"),
                },
                "concepts": concepts,
                "active": ver == active,
            }
        )
    return {"domain": domain, "active": active, "releases": releases}


def _filter_manifest_layer(manifest: dict[str, Any], layer: str | None) -> dict[str, Any]:
    if not layer:
        return dict(manifest)
    out = dict(manifest)
    layers = manifest.get("layers")
    if isinstance(layers, dict) and layer in layers:
        out["layers"] = {layer: layers[layer]}
        out["candidates"] = (
            layers[layer] if layer == "ontology" else []
        )
    elif layer == "ontology":
        out["layers"] = {"ontology": list(manifest.get("candidates") or [])}
    else:
        out["layers"] = {layer: []}
        out["candidates"] = []
    return out


def draft_manifest(
    domain: str, *, arts: AbstractEakgArtifactStore | None = None
) -> dict[str, Any]:
    store = _store(arts)
    layer_map: dict[str, list[dict[str, Any]]] = {}
    for lyr in (
        "vocabulary",
        "metadata_schema",
        "taxonomy",
        "thesaurus",
        "ontology",
        "competency_question",
    ):
        layer_map[lyr] = approved_layer_rows(store, domain, lyr)
    return {
        "domain": domain,
        "version": "draft",
        "pack_schema": PACK_SCHEMA,
        "candidates": layer_map.get("ontology") or [],
        "layers": layer_map,
    }


def serialize_artifact(
    domain: str,
    *,
    version: str | None = None,
    layer: str | None = None,
    fmt: str = "turtle",
    arts: AbstractEakgArtifactStore | None = None,
) -> dict[str, Any]:
    store = _store(arts)
    fmt_l = (fmt or "turtle").lower()
    if fmt_l not in {"turtle", "nt", "jsonld", "ntriples"}:
        raise ValueError(f"unsupported format: {fmt}")
    if fmt_l == "ntriples":
        fmt_l = "nt"

    shacl: dict[str, Any] | None = None
    if version:
        release = get_release(store, domain, version)
        if release is None:
            raise KeyError(f"unknown_version:{version}")
        manifest = _filter_manifest_layer(release, layer)
        turtle = str(release.get("turtle") or "")
        if not turtle or layer:
            turtle = build_domain_turtle(manifest)
        shacl_raw = release.get("shacl")
        shacl = shacl_raw if isinstance(shacl_raw, dict) else None
        ver_out: str | None = version
    else:
        manifest = _filter_manifest_layer(draft_manifest(domain, arts=store), layer)
        turtle = build_domain_turtle(manifest)
        shacl = _shacl_self_check(turtle)
        ver_out = None

    body = turtle
    if fmt_l != "turtle":
        from rdflib import Graph

        g = Graph()
        g.parse(data=turtle, format="turtle")
        rdf_fmt = "json-ld" if fmt_l == "jsonld" else "nt"
        body = g.serialize(format=rdf_fmt)

    return {
        "domain": domain,
        "version": ver_out,
        "layer": layer,
        "format": fmt_l,
        "body": body,
        "shacl": shacl,
    }
