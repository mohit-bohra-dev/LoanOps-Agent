"""Tests for v4 SHACL shapes + shacl_validate helper (ADR-035 Phase 2)."""

from __future__ import annotations

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, RDFS

from packages.capability_kg.ontology import (
    CLASS_BUSINESS_CONCEPT,
    CLASS_DOC_SECTION,
    PRED_SOURCE_PAGE_ID,
    loanops_ns,
)
from packages.capability_kg.shacl_validate import (
    DEFAULT_SHAPES_PATH,
    SOP_METADATA_SHAPES_PATH,
    load_shapes_graph,
    validate_graph,
)


def test_shapes_file_parses_as_valid_turtle() -> None:
    assert DEFAULT_SHAPES_PATH.is_file()
    graph = Graph()
    # Raises on invalid Turtle; a clean parse is the assertion.
    graph.parse(DEFAULT_SHAPES_PATH, format="turtle")
    assert len(graph) > 0


def test_validate_graph_on_empty_graph_does_not_crash() -> None:
    conforms, report = validate_graph(Graph())
    assert conforms is True
    assert isinstance(report, str)
    assert "Conforms: True" in report


def test_validate_graph_on_minimal_valid_graph_conforms() -> None:
    ns = loanops_ns()
    graph = Graph()
    concept = URIRef(ns["concept_minimal"])
    graph.add((concept, RDF.type, ns[CLASS_BUSINESS_CONCEPT]))
    graph.add((concept, RDFS.label, Literal("Minimal Concept")))
    graph.add((concept, RDFS.comment, Literal("A minimal valid definition.")))

    conforms, _report = validate_graph(graph)
    assert conforms is True


def test_validate_graph_flags_missing_required_property() -> None:
    ns = loanops_ns()
    graph = Graph()
    section = URIRef(ns["docsection_missing_page_id"])
    graph.add((section, RDF.type, ns[CLASS_DOC_SECTION]))
    # Intentionally omit sourcePageId.

    conforms, report = validate_graph(graph)
    assert conforms is False
    assert "Conforms: False" in report


def test_validate_graph_accepts_explicit_shapes_graph() -> None:
    ns = loanops_ns()
    data = Graph()
    section = URIRef(ns["docsection_with_page_id"])
    data.add((section, RDF.type, ns[CLASS_DOC_SECTION]))
    data.add((section, ns[PRED_SOURCE_PAGE_ID], Literal("page-123")))

    shapes = Graph()
    shapes.parse(DEFAULT_SHAPES_PATH, format="turtle")

    conforms, _report = validate_graph(data, shapes_graph=shapes)
    assert conforms is True


def test_sop_metadata_shapes_file_parses() -> None:
    assert SOP_METADATA_SHAPES_PATH.is_file()
    graph = Graph()
    graph.parse(SOP_METADATA_SHAPES_PATH, format="turtle")
    assert len(graph) > 0


def test_load_shapes_graph_includes_sop_metadata() -> None:
    core_only = load_shapes_graph(include_sop_metadata=False)
    with_sop = load_shapes_graph(include_sop_metadata=True)
    assert len(with_sop) > len(core_only)


def test_validate_graph_sop_document_requires_label() -> None:
    ns = loanops_ns()
    graph = Graph()
    doc = URIRef(ns["sop/missing_label"])
    graph.add((doc, RDF.type, ns["SopDocument"]))
    # Intentionally omit rdfs:label — sop_metadata SopDocumentShape fails.

    conforms, report = validate_graph(graph, include_sop_metadata=True)
    assert conforms is False
    assert "Conforms: False" in report


def test_validate_graph_sop_document_with_label_conforms() -> None:
    ns = loanops_ns()
    graph = Graph()
    doc = URIRef(ns["sop/with_label"])
    graph.add((doc, RDF.type, ns["SopDocument"]))
    graph.add((doc, RDFS.label, Literal("Escrow SOP")))

    conforms, _report = validate_graph(graph, include_sop_metadata=True)
    assert conforms is True
