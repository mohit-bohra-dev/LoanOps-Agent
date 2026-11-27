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

_SHAPES_DIR = Path(__file__).resolve().parent / "shapes"
DEFAULT_SHAPES_PATH = _SHAPES_DIR / "core.shapes.ttl"
SOP_METADATA_SHAPES_PATH = _SHAPES_DIR / "sop_metadata.shapes.ttl"


def load_shapes_graph(*, include_sop_metadata: bool = False) -> Graph:
    """Load bundled SHACL shapes (core always; optional SOP metadata shapes)."""
    graph = Graph()
    graph.parse(DEFAULT_SHAPES_PATH, format="turtle")
    if include_sop_metadata and SOP_METADATA_SHAPES_PATH.is_file():
        graph.parse(SOP_METADATA_SHAPES_PATH, format="turtle")
    return graph


def _load_default_shapes_graph() -> Graph:
    return load_shapes_graph(include_sop_metadata=False)


def validate_graph(
    data_graph: Graph,
    shapes_graph: Graph | None = None,
    *,
    include_sop_metadata: bool = False,
) -> tuple[bool, str]:
    """Validate ``data_graph`` against SHACL shapes.

    Args:
        data_graph: The RDF graph to validate (e.g. a capability KG or SOP
            extraction graph).
        shapes_graph: SHACL shapes graph. Defaults to bundled shapes when
            omitted (``core.shapes.ttl``, plus ``sop_metadata.shapes.ttl``
            when ``include_sop_metadata`` is True).
        include_sop_metadata: When ``shapes_graph`` is None, also load
            ``shapes/sop_metadata.shapes.ttl`` (SopDocument / DocSection).

    Returns:
        A ``(conforms, report_text)`` tuple. ``conforms`` is ``True`` when
        the data graph satisfies every shape; ``report_text`` is pyshacl's
        human-readable validation report (useful for logging/debugging even
        when ``conforms`` is ``True``).
    """
    import pyshacl

    shapes = (
        shapes_graph
        if shapes_graph is not None
        else load_shapes_graph(include_sop_metadata=include_sop_metadata)
    )

    conforms, _results_graph, results_text = pyshacl.validate(
        data_graph,
        shacl_graph=shapes,
        inference=None,
        abort_on_first=False,
        allow_infos=True,
        allow_warnings=True,
    )
    return bool(conforms), str(results_text)
