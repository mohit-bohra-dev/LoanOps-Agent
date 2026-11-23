"""SHACL validation for the capability KG (ADR-035 Phase 2).

Thin wrapper around ``pyshacl`` so callers never import the SHACL engine
directly (keeps the provider-boundary rule intact: this module is the single
seam domain code goes through for SHACL validation). Defaults to the
repo-local ``shapes/core.shapes.ttl`` shapes graph when the caller does not
supply one.
"""

from __future__ import annotations

from pathlib import Path

from rdflib import Graph

DEFAULT_SHAPES_PATH = Path(__file__).resolve().parent / "shapes" / "core.shapes.ttl"


def _load_default_shapes_graph() -> Graph:
    graph = Graph()
    graph.parse(DEFAULT_SHAPES_PATH, format="turtle")
    return graph


def validate_graph(data_graph: Graph, shapes_graph: Graph | None = None) -> tuple[bool, str]:
    """Validate ``data_graph`` against SHACL shapes.

    Args:
        data_graph: The RDF graph to validate (e.g. a capability KG or SOP
            extraction graph).
        shapes_graph: SHACL shapes graph. Defaults to
            ``shapes/core.shapes.ttl`` bundled with this package when omitted.

    Returns:
        A ``(conforms, report_text)`` tuple. ``conforms`` is ``True`` when
        the data graph satisfies every shape; ``report_text`` is pyshacl's
        human-readable validation report (useful for logging/debugging even
        when ``conforms`` is ``True``).
    """
    import pyshacl

    shapes = shapes_graph if shapes_graph is not None else _load_default_shapes_graph()

    conforms, _results_graph, results_text = pyshacl.validate(
        data_graph,
        shacl_graph=shapes,
        inference=None,
        abort_on_first=False,
        allow_infos=True,
        allow_warnings=True,
    )
    return bool(conforms), str(results_text)
