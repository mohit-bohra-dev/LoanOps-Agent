"""SKOS edge semantics: altLabel vs exactMatch, concept-to-concept turtle, mapping_scope."""

from __future__ import annotations

from pathlib import Path

import pytest
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import SKOS

from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_review import decide
from packages.eakg.semantic.release import build_domain_turtle, rebuild
from packages.eakg.semantic.state import semantic_repository_id, signature
from packages.eakg.semantic.thesaurus import run_thesaurus_discovery
from packages.eakg.semantic.validation import build_validation_matrix


@pytest.fixture
def file_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FileEakgArtifactStore:
    root = tmp_path / "store"
    reg = tmp_path / "repositories.yaml"
    reg.write_text("repositories: []\n", encoding="utf-8")
    store = FileEakgArtifactStore(root, registry_path=reg)
    store.ensure_schema()
    monkeypatch.setenv("EAKG_STORE__BACKEND", "file")
    monkeypatch.setenv("EAKG_STORE__FILE_SHARD_DIR", str(root))
    monkeypatch.setenv("EAKG__REGISTRY_PATH", str(reg))
    from packages.common.settings import get_settings

    get_settings.cache_clear()
    return store


def _approve_vocab(
    store: FileEakgArtifactStore,
    label: str,
    *,
    alt_labels: list[str] | None = None,
    definition: str | None = None,
) -> str:
    sig = signature("escrow", "concept", label, layer="vocabulary")
    store.append_proposal(
        semantic_repository_id("escrow", "vocabulary"),
        {
            "candidate_id": sig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "concept",
            "label": label,
            "pref_label": label,
            "normalized_label": label.lower(),
            "signature": sig,
            "status": "proposed",
            "source": "structural",
            "proposed_by": "alice",
            "definition": definition or f"{label} definition",
            "alt_labels": list(alt_labels or []),
            "evidence": [{"page_id": "1", "quote": label}],
            "created_at": "t",
            "updated_at": "t",
        },
    )
    st = rebuild(store, "escrow", layer="vocabulary")[sig]
    decide(
        sig,
        "approve",
        reviewer="bob",
        expected_revision=st.revision,
        domain="escrow",
        arts=store,
    )
    return sig


@pytest.mark.asyncio
async def test_alias_not_proposed_as_exact_match(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _approve_vocab(file_store, "Escrow Analysis", alt_labels=["EA"])
    file_store.put_kv("docs.crawl_manifest", {"pages": {}})

    class _NoEmb:
        async def embed(self, text: str) -> object:
            raise RuntimeError("no emb")

    monkeypatch.setattr(
        "packages.eakg.semantic.thesaurus.get_embedding_provider", lambda: _NoEmb()
    )
    report = await run_thesaurus_discovery({"domain": "escrow", "_arts": file_store})
    assert report["status"] == "ok"
    props = file_store.read_proposals(semantic_repository_id("escrow", "thesaurus"))
    exacts = [p for p in props if p.get("kind") == "exact_match"]
    assert exacts == []


def test_altlabel_emitted_not_exactmatch_turtle() -> None:
    loanops = Namespace("https://loanops.local/ontology/")
    turtle = build_domain_turtle(
        {
            "domain": "escrow",
            "layers": {
                "vocabulary": [
                    {
                        "kind": "concept",
                        "label": "Escrow Analysis",
                        "pref_label": "Escrow Analysis",
                        "alt_labels": ["EA"],
                        "definition": "Annual escrow review.",
                    }
                ]
            },
        }
    )
    g = Graph()
    g.parse(data=turtle, format="turtle")
    concept = URIRef(loanops["escrow/concept/escrow_analysis"])
    assert (concept, SKOS.altLabel, Literal("EA")) in g
    assert not list(g.triples((None, SKOS.exactMatch, None)))


def test_related_symmetric_between_vocab_iris() -> None:
    loanops = Namespace("https://loanops.local/ontology/")
    turtle = build_domain_turtle(
        {
            "domain": "escrow",
            "layers": {
                "vocabulary": [
                    {
                        "kind": "concept",
                        "label": "Escrow Analysis",
                        "pref_label": "Escrow Analysis",
                        "definition": "Annual review.",
                    },
                    {
                        "kind": "concept",
                        "label": "Shortage",
                        "pref_label": "Shortage",
                        "definition": "Deficit in escrow.",
                    },
                ],
                "thesaurus": [
                    {
                        "kind": "related",
                        "label": "escrow analysis related shortage",
                        "pref_label": "escrow analysis related shortage",
                        "relation": {
                            "subject_id": "escrow analysis",
                            "predicate": "related",
                            "object_id": "shortage",
                            "origin": "steward",
                            "status": "approved",
                        },
                    }
                ],
            },
        }
    )
    g = Graph()
    g.parse(data=turtle, format="turtle")
    a = URIRef(loanops["escrow/concept/escrow_analysis"])
    b = URIRef(loanops["escrow/concept/shortage"])
    assert (a, SKOS.related, b) in g
    assert (b, SKOS.related, a) in g
    # Edge candidate must not be the triple subject.
    edge_iri = URIRef(
        loanops["escrow/related/escrow_analysis_related_shortage"]
    )
    assert (edge_iri, SKOS.related, b) not in g


def test_broader_between_vocab_iris() -> None:
    loanops = Namespace("https://loanops.local/ontology/")
    turtle = build_domain_turtle(
        {
            "domain": "escrow",
            "layers": {
                "vocabulary": [
                    {
                        "kind": "concept",
                        "label": "Shortage",
                        "definition": "Deficit.",
                    },
                    {
                        "kind": "concept",
                        "label": "Escrow Exception",
                        "definition": "Exception category.",
                    },
                ],
                "taxonomy": [
                    {
                        "kind": "broader",
                        "label": "shortage broader escrow exception",
                        "relation": {
                            "subject_id": "shortage",
                            "predicate": "broader",
                            "object_id": "escrow exception",
                            "origin": "steward",
                            "status": "approved",
                        },
                    }
                ],
            },
        }
    )
    g = Graph()
    g.parse(data=turtle, format="turtle")
    child = URIRef(loanops["escrow/concept/shortage"])
    parent = URIRef(loanops["escrow/concept/escrow_exception"])
    assert (child, SKOS.broader, parent) in g


def test_intra_scheme_close_match_reified_not_asserted() -> None:
    loanops = Namespace("https://loanops.local/ontology/")
    turtle = build_domain_turtle(
        {
            "domain": "escrow",
            "layers": {
                "vocabulary": [
                    {"kind": "concept", "label": "Alpha", "definition": "A."},
                    {"kind": "concept", "label": "Beta", "definition": "B."},
                ],
                "thesaurus": [
                    {
                        "kind": "close_match",
                        "label": "alpha close_match beta",
                        "relation": {
                            "subject_id": "alpha",
                            "predicate": "close_match",
                            "object_id": "beta",
                            "mapping_scope": "intra_scheme_similarity",
                            "origin": "steward",
                            "status": "approved",
                        },
                    }
                ],
            },
        }
    )
    g = Graph()
    g.parse(data=turtle, format="turtle")
    a = URIRef(loanops["escrow/concept/alpha"])
    b = URIRef(loanops["escrow/concept/beta"])
    assert (a, SKOS.closeMatch, b) not in g
    statuses = {
        str(o)
        for n in g.subjects(predicate=loanops["hasReviewStatus"])
        for o in g.objects(n, loanops["hasReviewStatus"])
    }
    assert "intra_scheme_similarity" in statuses


def test_cross_scheme_close_match_asserted() -> None:
    loanops = Namespace("https://loanops.local/ontology/")
    turtle = build_domain_turtle(
        {
            "domain": "escrow",
            "layers": {
                "vocabulary": [
                    {"kind": "concept", "label": "Alpha", "definition": "A."},
                    {"kind": "concept", "label": "Beta", "definition": "B."},
                ],
                "thesaurus": [
                    {
                        "kind": "close_match",
                        "label": "alpha close_match beta",
                        "relation": {
                            "subject_id": "alpha",
                            "predicate": "close_match",
                            "object_id": "beta",
                            "mapping_scope": "cross_scheme",
                            "origin": "steward",
                            "status": "approved",
                        },
                    }
                ],
            },
        }
    )
    g = Graph()
    g.parse(data=turtle, format="turtle")
    a = URIRef(loanops["escrow/concept/alpha"])
    b = URIRef(loanops["escrow/concept/beta"])
    assert (a, SKOS.closeMatch, b) in g


def test_cross_scheme_exact_match_asserted() -> None:
    loanops = Namespace("https://loanops.local/ontology/")
    turtle = build_domain_turtle(
        {
            "domain": "escrow",
            "layers": {
                "vocabulary": [
                    {"kind": "concept", "label": "Alpha", "definition": "A."},
                    {"kind": "concept", "label": "Beta", "definition": "B."},
                ],
                "thesaurus": [
                    {
                        "kind": "exact_match",
                        "label": "alpha exact_match beta",
                        "relation": {
                            "subject_id": "alpha",
                            "predicate": "exact_match",
                            "object_id": "beta",
                            "mapping_scope": "cross_scheme",
                            "origin": "steward",
                            "status": "approved",
                        },
                    }
                ],
            },
        }
    )
    g = Graph()
    g.parse(data=turtle, format="turtle")
    a = URIRef(loanops["escrow/concept/alpha"])
    b = URIRef(loanops["escrow/concept/beta"])
    assert (a, SKOS.exactMatch, b) in g


def test_dangling_edge_skipped_no_mint() -> None:
    loanops = Namespace("https://loanops.local/ontology/")
    turtle = build_domain_turtle(
        {
            "domain": "escrow",
            "layers": {
                "vocabulary": [
                    {"kind": "concept", "label": "Alpha", "definition": "A."},
                ],
                "thesaurus": [
                    {
                        "kind": "related",
                        "label": "alpha related missing",
                        "relation": {
                            "subject_id": "alpha",
                            "predicate": "related",
                            "object_id": "does not exist",
                            "origin": "steward",
                            "status": "approved",
                        },
                    }
                ],
            },
        }
    )
    g = Graph()
    g.parse(data=turtle, format="turtle")
    a = URIRef(loanops["escrow/concept/alpha"])
    ghost = URIRef(loanops["escrow/concept/does_not_exist"])
    assert (a, SKOS.related, ghost) not in g


def test_altlabel_as_exactmatch_blocks_validation(
    file_store: FileEakgArtifactStore,
) -> None:
    _approve_vocab(file_store, "Escrow Analysis", alt_labels=["EA"])
    label = "ea exact_match escrow analysis"
    sig = signature("escrow", "exact_match", label, layer="thesaurus")
    file_store.append_proposal(
        semantic_repository_id("escrow", "thesaurus"),
        {
            "candidate_id": sig,
            "domain": "escrow",
            "layer": "thesaurus",
            "kind": "exact_match",
            "label": label,
            "pref_label": label,
            "normalized_label": label,
            "signature": sig,
            "status": "proposed",
            "source": "structural",
            "proposed_by": "alice",
            "relation": {
                "subject_id": "ea",
                "predicate": "exact_match",
                "object_id": "escrow analysis",
            },
            "evidence": [{"page_id": "vocabulary", "quote": "altLabel of escrow analysis"}],
            "created_at": "t",
            "updated_at": "t",
        },
    )
    st = rebuild(file_store, "escrow", layer="thesaurus")[sig]
    decide(
        sig,
        "approve",
        reviewer="bob",
        expected_revision=st.revision,
        domain="escrow",
        arts=file_store,
    )
    matrix = build_validation_matrix("escrow", arts=file_store)
    row = next(r for r in matrix["rows"] if r["check"] == "altlabel_as_exactmatch")
    assert row["status"] == "fail"
    assert row["blocking"] is True


@pytest.mark.asyncio
async def test_rejected_and_duplicate_skip(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _approve_vocab(file_store, "Escrow Analysis")
    _approve_vocab(file_store, "Shortage")
    file_store.put_kv(
        "docs.crawl_manifest",
        {
            "pages": {
                "10": {"title": "Escrow Analysis", "path": "a.md", "version": "1"},
                "20": {"title": "Shortage", "path": "b.md", "version": "1"},
            }
        },
    )
    file_store.put_kv(
        "docs.doc_links",
        {"edges": [{"from": "10#root", "to": "20#root"}]},
    )

    class _NoEmb:
        async def embed(self, text: str) -> object:
            raise RuntimeError("no emb")

    monkeypatch.setattr(
        "packages.eakg.semantic.thesaurus.get_embedding_provider", lambda: _NoEmb()
    )
    r1 = await run_thesaurus_discovery({"domain": "escrow", "_arts": file_store})
    assert r1["candidates_written"] >= 1
    props = file_store.read_proposals(semantic_repository_id("escrow", "thesaurus"))
    related = [p for p in props if p.get("kind") == "related"]
    assert len(related) == 1
    sig = related[0]["signature"]
    st = rebuild(file_store, "escrow", layer="thesaurus")[sig]
    decide(
        sig,
        "reject",
        reviewer="bob",
        expected_revision=st.revision,
        domain="escrow",
        arts=file_store,
    )
    r2 = await run_thesaurus_discovery({"domain": "escrow", "_arts": file_store})
    assert r2["candidates_written"] == 0
    props2 = file_store.read_proposals(semantic_repository_id("escrow", "thesaurus"))
    assert len([p for p in props2 if p.get("kind") == "related"]) == 1


@pytest.mark.asyncio
async def test_embedding_sets_intra_scheme_mapping_scope(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _approve_vocab(file_store, "Alpha")
    _approve_vocab(file_store, "Beta")
    file_store.put_kv("docs.crawl_manifest", {"pages": {}})

    class _Emb:
        async def embed(self, text: str) -> object:
            return type("R", (), {"vector": [1.0, 0.0, 0.0]})()

    monkeypatch.setattr(
        "packages.eakg.semantic.thesaurus.get_embedding_provider", lambda: _Emb()
    )
    await run_thesaurus_discovery(
        {
            "domain": "escrow",
            "similarity_threshold": 0.5,
            "max_close_matches_per_term": 5,
            "_arts": file_store,
        }
    )
    props = file_store.read_proposals(semantic_repository_id("escrow", "thesaurus"))
    closes = [p for p in props if p.get("kind") == "close_match"]
    assert closes
    assert closes[0]["relation"]["mapping_scope"] == "intra_scheme_similarity"


@pytest.mark.asyncio
async def test_different_concept_suppresses_embedding_pair(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _approve_vocab(file_store, "Alpha", definition="Alpha concept.")
    _approve_vocab(file_store, "Beta", definition="Beta concept.")
    file_store.put_kv("docs.crawl_manifest", {"pages": {}})
    monkeypatch.setattr(
        "packages.eakg.semantic.thesaurus._different_concept_pairs",
        lambda arts, domain: {("alpha", "beta")},
    )

    class _Emb:
        async def embed(self, text: str) -> object:
            return type("R", (), {"vector": [1.0, 0.0]})()

    monkeypatch.setattr(
        "packages.eakg.semantic.thesaurus.get_embedding_provider", lambda: _Emb()
    )
    await run_thesaurus_discovery(
        {
            "domain": "escrow",
            "similarity_threshold": 0.5,
            "_arts": file_store,
        }
    )
    props = file_store.read_proposals(semantic_repository_id("escrow", "thesaurus"))
    closes = [p for p in props if p.get("kind") == "close_match"]
    assert closes == []


def test_different_concept_pairs_from_sense_decision(
    file_store: FileEakgArtifactStore,
) -> None:
    from packages.eakg.semantic.thesaurus import _different_concept_pairs

    sig = signature("escrow", "concept", "Alpha", layer="vocabulary")
    file_store.append_proposal(
        semantic_repository_id("escrow", "vocabulary"),
        {
            "candidate_id": sig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Alpha",
            "pref_label": "Alpha",
            "normalized_label": "alpha",
            "signature": sig,
            "status": "proposed",
            "source": "structural",
            "proposed_by": "alice",
            "sense_suggestions": [
                {
                    "suggested_action": "different_concept",
                    "other_label": "Beta",
                    "requires_review": True,
                }
            ],
            "evidence": [{"page_id": "1", "quote": "Alpha"}],
            "created_at": "t",
            "updated_at": "t",
        },
    )
    blocked = _different_concept_pairs(file_store, "escrow")
    assert ("alpha", "beta") in blocked
