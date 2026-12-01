"""Tests for ADR-038 Phase 4: relationship origin, context, evidence_refs, and inferred vs approved RDF."""

from __future__ import annotations

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, SKOS

from packages.eakg.semantic.release import RELATION_PREDICATE_GAPS, build_domain_turtle
from packages.vocab.bridge import candidate_to_semantic_proposal
from packages.vocab.config_schema import CommonRunConfig
from packages.vocab.models import DocumentSegment, RawMention
from packages.vocab.processing.aggregator import aggregate_mentions
from packages.vocab.processing.context_resolver import resolve_mention_contexts
from packages.vocab.processing.relations import annotate_relation_hints


def test_relation_hints_carry_origin_and_evidence_refs_without_invented_context() -> None:
    segments = [
        DocumentSegment(
            doc_id="billing_sop_1",
            segment_id="s1",
            source_type="confluence_page",
            space_key="BILL",
            text="Escrow Account and Escrow Account Balance.",
        )
    ]
    mentions = [
        RawMention(
            surface_form="Escrow Account",
            definition="Trust account for taxes.",
            doc_id="billing_sop_1",
            segment_id="s1",
            quote="Escrow Account",
            extractor_id="regex_rules",
            extractor_version="1.0",
        ),
        RawMention(
            surface_form="Escrow Account Balance",
            definition="Current funds in escrow.",
            doc_id="billing_sop_1",
            segment_id="s1",
            quote="Escrow Account Balance",
            extractor_id="regex_rules",
            extractor_version="1.0",
        ),
    ]
    resolve_mention_contexts(mentions, segments, domain="escrow")
    cands = aggregate_mentions(mentions, config=CommonRunConfig(domain="escrow"))
    count = annotate_relation_hints(cands, threshold=0.70)
    assert count >= 1

    hint = next(h for c in cands for h in c.duplicate_of_suggestions)
    assert hint.origin == "inferred"
    assert hint.context is None
    assert len(hint.evidence_refs) >= 1

    prop = candidate_to_semantic_proposal(
        next(c for c in cands if c.duplicate_of_suggestions), domain="escrow"
    )
    forwarded = prop["duplicate_of_suggestions"][0]
    assert forwarded["origin"] == "inferred"
    assert forwarded["context"] is None
    assert len(forwarded["evidence_refs"]) >= 1


def test_build_domain_turtle_distinguishes_inferred_vs_gap_relations() -> None:
    loanops = Namespace("https://loanops.local/ontology/")
    prov_ns = Namespace("http://www.w3.org/ns/prov#")
    turtle = build_domain_turtle(
        {
            "domain": "servicing",
            "candidates": [
                {
                    "candidate_id": "c_inferred",
                    "kind": "concept",
                    "label": "Billing Customer",
                    "definition": "Customer in billing.",
                    "relation": {
                        "predicate": "broader",
                        "object_label": "Customer",
                        "origin": "inferred",
                        "status": "proposed",
                        "context": {"department": "Billing"},
                        "evidence_refs": ["qhash_inf"],
                    },
                },
                {
                    "candidate_id": "c_approved",
                    "kind": "concept",
                    "label": "Payment Schedule",
                    "definition": "Schedule of loan payments.",
                    "relation": {
                        "predicate": "supported_by_api",
                        "object_label": "getPaymentSchedule",
                        "origin": "steward",
                        "status": "approved",
                    },
                },
            ],
        }
    )
    g = Graph()
    g.parse(data=turtle, format="turtle")

    inf_concept = URIRef("https://loanops.local/ontology/servicing/concept/billing_customer")
    # Label slug uses underscores via normalize_label
    cust_iri = URIRef("https://loanops.local/ontology/servicing/concept/customer")
    # Inferred relation must NOT be a direct skos:broader triple
    assert (inf_concept, SKOS.broader, cust_iri) not in g
    rel_nodes = list(g.subjects(RDF.type, loanops["ConceptRelationship"]))
    assert len(rel_nodes) == 2
    statuses = {str(o) for n in rel_nodes for o in g.objects(n, loanops["hasReviewStatus"])}
    assert "inferred" in statuses
    assert "gap_pending_adr" in statuses

    inf_node = next(
        n for n in rel_nodes if (n, loanops["hasReviewStatus"], Literal("inferred")) in g
    )
    assert (inf_node, loanops["relatedConcept"], cust_iri) in g
    assert len(list(g.objects(inf_node, prov_ns["wasDerivedFrom"]))) == 1
    assert len(list(g.objects(inf_node, loanops["appliesInContext"]))) == 1

    # supported_by_api must NOT assert loanops:implementedBy (domain/range mismatch)
    app_concept = URIRef("https://loanops.local/ontology/servicing/concept/payment_schedule")
    api_iri = URIRef("https://loanops.local/ontology/servicing/concept/getpaymentschedule")
    assert (app_concept, loanops["implementedBy"], api_iri) not in g


def test_capability_relation_gap_is_flagged_for_adr() -> None:
    assert "implemented_by_capability" in RELATION_PREDICATE_GAPS
    assert "supported_by_api" in RELATION_PREDICATE_GAPS
