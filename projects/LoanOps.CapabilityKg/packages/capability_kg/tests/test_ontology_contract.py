"""1-to-1 contract: ontology.py ↔ ontology.ttl ↔ writers/docs loanops: tokens."""

from __future__ import annotations

import re
from pathlib import Path

import packages.capability_kg.ontology as ont
from packages.capability_kg.ontology import ONTOLOGY_TTL_PATH, load_ontology_graph
from rdflib.namespace import OWL, RDF, RDFS
from rdflib.term import Node

_REPO_ROOT = Path(__file__).resolve().parents[5]

_SCAN_PATHS = (
    _REPO_ROOT / "projects/LoanOps.CapabilityKg/packages/capability_kg/sparql.py",
    _REPO_ROOT / "projects/LoanOps.Eakg/packages/eakg/query.py",
    _REPO_ROOT / "projects/LoanOps.Eakg/packages/eakg/process_graph.py",
    _REPO_ROOT / "docs/CAPABILITY_ONTOLOGY.md",
    _REPO_ROOT / "docs/PIPELINES.md",
    _REPO_ROOT / "presentations/eakg-guide/LoanOps-EAKG-Guide.html",
)

# Instance / resource local-name prefixes (not vocabulary terms).
_INSTANCE_PREFIXES = (
    "cap_",
    "op_",
    "app_",
    "repo_",
    "perm_",
    "domain_",
    "mcp_",
    "evidence_",
    "code_",
    "pkg_",
    "topic_",
    "proxy_",
    "route_",
    "rel_",
)

_TOKEN_RE = re.compile(r"loanops:([A-Za-z][A-Za-z0-9_]*)")


def _python_class_names() -> set[str]:
    return {v for k, v in vars(ont).items() if k.startswith("CLASS_") and isinstance(v, str)}


def _python_pred_names() -> set[str]:
    return {v for k, v in vars(ont).items() if k.startswith("PRED_") and isinstance(v, str)}


def _ttl_terms(kind: Node) -> set[str]:
    g = load_ontology_graph()
    ns = str(ont.loanops_ns())
    out: set[str] = set()
    for s, _p, _o in g.triples((None, RDF.type, kind)):
        if str(s).startswith(ns):
            out.add(str(s)[len(ns) :])
    return out


def test_ontology_ttl_exists() -> None:
    assert ONTOLOGY_TTL_PATH.is_file()


def test_classes_match_ttl() -> None:
    py = _python_class_names()
    ttl = _ttl_terms(OWL.Class)
    assert py == ttl, f"class drift py-ttl={sorted(py - ttl)} ttl-py={sorted(ttl - py)}"


def test_predicates_match_ttl_and_have_meta() -> None:
    py = _python_pred_names()
    g = load_ontology_graph()
    ns = str(ont.loanops_ns())
    ttl: set[str] = set()
    for kind in (OWL.ObjectProperty, OWL.DatatypeProperty):
        for s, _p, _o in g.triples((None, RDF.type, kind)):
            if str(s).startswith(ns):
                ttl.add(str(s)[len(ns) :])
    assert py == ttl, f"pred drift py-ttl={sorted(py - ttl)} ttl-py={sorted(ttl - py)}"

    missing_meta: list[str] = []
    for name in sorted(ttl):
        uri = ont.loanops_ns()[name]
        if not any(g.triples((uri, RDFS.label, None))):
            missing_meta.append(f"{name}:label")
        if not any(g.triples((uri, RDFS.comment, None))):
            missing_meta.append(f"{name}:comment")
        if not any(g.triples((uri, RDFS.range, None))):
            missing_meta.append(f"{name}:range")
    assert not missing_meta, f"predicate missing rdfs meta: {missing_meta}"


def test_scanned_loanops_tokens_are_in_ontology() -> None:
    allowed = _python_class_names() | _python_pred_names()
    # Relationship kinds appear as literals, not loanops: IRIs — ignore if scanned.
    unknown: dict[str, list[str]] = {}
    for path in _SCAN_PATHS:
        assert path.is_file(), f"missing scan target: {path}"
        text = path.read_text(encoding="utf-8")
        for match in _TOKEN_RE.finditer(text):
            token = match.group(1)
            if any(token.startswith(p) for p in _INSTANCE_PREFIXES):
                continue
            if token in allowed:
                continue
            unknown.setdefault(token, []).append(str(path.relative_to(_REPO_ROOT)))
    assert not unknown, f"unknown loanops: tokens: {unknown}"


def test_load_ontology_graph_rewrites_namespace() -> None:
    alt = "https://example.test/ontology/"
    g = load_ontology_graph(alt)
    subjects = {str(s) for s, _p, _o in g}
    assert any(s.startswith(alt) for s in subjects)
    assert not any(s.startswith(ont.DEFAULT_NAMESPACE) and "Capability" in s for s in subjects)
