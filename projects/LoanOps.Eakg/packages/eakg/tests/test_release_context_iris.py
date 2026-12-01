"""Tests for ADR-038 Phase 3: stable concept_iri minting, collision-safe packs, ORG RDF, SHACL."""

from __future__ import annotations

from pathlib import Path

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, SKOS

from packages.capability_kg.shacl_validate import validate_graph
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_review import decide
from packages.eakg.semantic.release import (
    build_domain_turtle,
    compute_concept_iri,
    get_release,
    publish,
)
from packages.eakg.semantic.state import semantic_repository_id


def _make_store(tmp_path: Path) -> FileEakgArtifactStore:
    store = FileEakgArtifactStore(
        tmp_path / "artifacts",
        registry_path=tmp_path / "registry.json",
    )
    store.ensure_schema()
    return store


def test_collision_safe_iri_preserves_first_and_suffixes_second() -> None:
    first = compute_concept_iri("servicing", "concept", "Customer", "cid-aaaa1111")
    assert first == "https://loanops.local/ontology/servicing/concept/customer"

    second = compute_concept_iri(
        "servicing",
        "concept",
        "Customer",
        "cid-bbbb2222",
        existing_iris={first},
    )
    assert second == "https://loanops.local/ontology/servicing/concept/customer-bbbb2222"


def test_approve_mints_concept_id_and_iri_and_publish_avoids_collision(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    repo = semantic_repository_id("servicing", "vocabulary")
    store.append_proposal(
        repo,
        {
            "candidate_id": "cand_cust_bill",
            "signature": "cand_cust_bill",
            "domain": "servicing",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Customer",
            "normalized_label": "customer",
            "definition": "Account holder billed monthly for loan servicing fees.",
            "status": "proposed",
            "definitions": [
                {
                    "definition_id": "def_bill",
                    "text": "Account holder billed monthly for loan servicing fees.",
                    "context": {
                        "department": "Billing",
                        "domain": "servicing",
                        "application": "billing-ledger",
                        "process": "invoicing",
                        "note": "Billing context",
                    },
                    "evidence_refs": ["qhash1"],
                    "status": "unverified",
                }
            ],
        },
    )
    store.append_proposal(
        repo,
        {
            "candidate_id": "cand_cust_supp",
            "signature": "cand_cust_supp",
            "domain": "servicing",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Customer",
            "normalized_label": "customer",
            "definition": "Borrower opening a support ticket.",
            "status": "proposed",
            "definitions": [
                {
                    "definition_id": "def_supp",
                    "text": "Borrower opening a support ticket.",
                    "context": {
                        "department": "Support",
                        "domain": "servicing",
                        "application": "support-desk",
                        "process": "case-resolution",
                        "note": "Support context",
                    },
                    "evidence_refs": ["qhash2"],
                    "status": "unverified",
                }
            ],
        },
    )

    decide(
        "cand_cust_bill",
        "modify",
        reviewer="steward_alice",
        expected_revision=0,
        domain="servicing",
        patch={"definition_status": {"definition_id": "def_bill", "status": "approved"}},
        arts=store,
    )
    decide(
        "cand_cust_supp",
        "modify",
        reviewer="steward_alice",
        expected_revision=0,
        domain="servicing",
        patch={"definition_status": {"definition_id": "def_supp", "status": "approved"}},
        arts=store,
    )
    r1 = decide(
        "cand_cust_bill",
        "approve",
        reviewer="steward_alice",
        expected_revision=1,
        domain="servicing",
        arts=store,
    )
    r2 = decide(
        "cand_cust_supp",
        "approve",
        reviewer="steward_alice",
        expected_revision=1,
        domain="servicing",
        arts=store,
    )
    assert r1["concept_id"].startswith("cid-")
    assert r2["concept_id"].startswith("cid-")
    assert r1["concept_iri"] == "https://loanops.local/ontology/servicing/concept/customer"
    assert r2["concept_iri"].startswith(
        "https://loanops.local/ontology/servicing/concept/customer-"
    )
    assert r1["concept_iri"] != r2["concept_iri"]

    pub = publish("servicing", reviewer="steward_alice", arts=store)
    assert pub["status"] == "ok"
    assert pub["shacl"]["conforms"] is True

    manifest = get_release(store, "servicing", pub["version"])
    assert manifest is not None
    turtle = manifest["turtle"]
    g = Graph()
    g.parse(data=turtle, format="turtle")

    loanops = Namespace("https://loanops.local/ontology/")
    org_ns = Namespace("http://www.w3.org/ns/org#")
    prov_ns = Namespace("http://www.w3.org/ns/prov#")

    # Both concepts exist as distinct subjects
    concepts = set(g.subjects(RDF.type, SKOS.Concept))
    assert URIRef(r1["concept_iri"]) in concepts
    assert URIRef(r2["concept_iri"]) in concepts

    # Literal + resource-valued skos:definition + W3C ORG + appliesInContext
    defs_r1 = list(g.objects(URIRef(r1["concept_iri"]), SKOS.definition))
    assert any(isinstance(d, Literal) for d in defs_r1)
    res_defs_r1 = [d for d in defs_r1 if isinstance(d, URIRef)]
    assert len(res_defs_r1) == 1
    def_node = res_defs_r1[0]
    assert (def_node, RDF.value, Literal("Account holder billed monthly for loan servicing fees.")) in g
    assert (def_node, SKOS.scopeNote, Literal("Billing context")) in g
    assert len(list(g.objects(def_node, prov_ns["wasDerivedFrom"]))) == 1

    ctx_targets = list(g.objects(def_node, loanops["appliesInContext"]))
    assert len(ctx_targets) == 3
    assert any((t, RDF.type, org_ns["OrganizationalUnit"]) in g for t in ctx_targets)
    assert any((t, RDF.type, loanops["Application"]) in g for t in ctx_targets)
    assert any((t, RDF.type, loanops["BusinessProcess"]) in g for t in ctx_targets)


def test_shacl_rejects_contextual_definition_without_rdf_value() -> None:
    g = Graph()
    loanops = Namespace("https://loanops.local/ontology/")
    bad_def = URIRef("https://loanops.local/ontology/servicing/concept/customer/def/bad")
    dept = URIRef("https://loanops.local/ontology/org/billing")
    g.add((bad_def, loanops["appliesInContext"], dept))
    conforms, report = validate_graph(g)
    assert conforms is False
    assert "rdf:value" in report or "ContextualDefinitionShape" in report


def test_build_domain_turtle_legacy_candidate_still_works() -> None:
    turtle = build_domain_turtle(
        {
            "domain": "escrow",
            "candidates": [
                {
                    "candidate_id": "c1",
                    "kind": "concept",
                    "label": "Escrow Account",
                    "definition": "Trust account holding tax and insurance funds.",
                }
            ],
        }
    )
    g = Graph()
    g.parse(data=turtle, format="turtle")
    conforms, _ = validate_graph(g)
    assert conforms is True


def test_unverified_contextual_definitions_are_not_published() -> None:
    turtle = build_domain_turtle(
        {
            "domain": "servicing",
            "candidates": [
                {
                    "candidate_id": "c1",
                    "kind": "concept",
                    "label": "Customer",
                    "definition": "Unverified scalar should also be omitted when defs exist.",
                    "definitions": [
                        {
                            "definition_id": "d_u",
                            "text": "Unverified billing party.",
                            "context": {"department": "Billing", "note": "secret"},
                            "status": "unverified",
                            "evidence_refs": ["qh"],
                        }
                    ],
                }
            ],
        }
    )
    g = Graph()
    g.parse(data=turtle, format="turtle")
    loanops = Namespace("https://loanops.local/ontology/")
    assert len(list(g.subjects(RDF.type, SKOS.Concept))) == 1
    # No resource-valued definition nodes, no ORG links from unverified defs.
    assert list(g.subjects(loanops["appliesInContext"])) == []
    concept = next(g.subjects(RDF.type, SKOS.Concept))
    assert list(g.objects(concept, SKOS.definition)) == []
