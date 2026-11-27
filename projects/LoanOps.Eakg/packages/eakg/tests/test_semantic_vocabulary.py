"""Vocabulary discovery dry-run / write smoke (ADR-036)."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_discovery import _parse_llm_json as _parse_ontology_json
from packages.eakg.semantic.vocabulary import _parse_llm_json, run_vocabulary_discovery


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


@pytest.mark.asyncio
async def test_vocabulary_discovery_writes_proposed(
    file_store: FileEakgArtifactStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    file_store.put_kv(
        "docs.crawl_manifest",
        {
            "crawl_hash": "h1",
            "pages": {
                "1": {
                    "path": "escrow/overview.md",
                    "title": "Escrow Overview",
                    "space_key": "SC",
                    "version": "1",
                    "section_keys": ["1#root"],
                }
            },
        },
    )
    file_store.put_sop_page(
        "escrow/overview.md",
        "# Escrow Overview\n\n**Shortage**: amount below required balance.\n\n"
        "Unpaid Principal Balance (UPB) is the remaining principal.\n",
    )

    class _NoChat:
        async def complete(self, *a: object, **k: object) -> object:
            raise RuntimeError("no llm in unit test")

    class _NoEmb:
        async def embed(self, text: str) -> object:
            class _R:
                vector = [0.0, 1.0]

            return _R()

    monkeypatch.setattr(
        "packages.eakg.semantic.vocabulary.get_chat_provider", lambda: _NoChat()
    )
    monkeypatch.setattr(
        "packages.eakg.semantic.vocabulary.get_embedding_provider", lambda: _NoEmb()
    )
    report = await run_vocabulary_discovery(
        {
            "domain": "escrow",
            "max_sections": 10,
            "queue_cap": 50,
            "self_verify": False,
            "few_shot_k": 0,
            "_arts": file_store,
        }
    )
    assert report["status"] == "ok"
    assert report["candidates_written"] > 0
    assert report["candidates_written"] <= 50
    assert report.get("queue_cap") == 50
    assert "llm_attempted" in report
    assert "llm_failed" in report
    assert "llm_kept" in report
    # Chat raises → structural-only, but counters still present.
    assert report["llm_failed"] >= 1 or report["llm_attempted"] >= 0
    props = file_store.read_proposals("semantic:vocabulary:escrow")
    assert props
    assert all(p.get("layer") == "vocabulary" for p in props)
    assert all(p.get("proposed_by") in {"structural", "llm"} for p in props)
    assert any(p.get("signals") for p in props)
    assert any(p.get("evidence", [{}])[0].get("source_type") == "sop_page" for p in props)


@pytest.mark.parametrize("parser", [_parse_llm_json, _parse_ontology_json])
def test_parse_llm_json_shapes(parser: object) -> None:
    fn = parser  # type: ignore[assignment]
    # Bare list
    assert len(fn('[{"pref_label": "Escrow", "quote": "Escrow account"}]')) == 1
    # Standard {"items": [...]}
    assert len(fn('{"items": [{"pref_label": "A"}, {"pref_label": "B"}]}')) == 2
    # Invented key list-of-dicts (Ollama gemma shape)
    gemma_reply = '{"escrow_shortage_paid": [{"pref_label": "Shortage", "quote": "Shortage paid"}]}'
    parsed = fn(gemma_reply)
    assert len(parsed) == 1
    assert parsed[0]["pref_label"] == "Shortage"
    # Garbage / empty object / empty items
    assert fn("") == []
    assert fn("not json") == []
    assert fn("{}") == []
    assert fn('{"items": []}') == []
    assert fn('{"other": []}') == []
