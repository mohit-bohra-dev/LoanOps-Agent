"""Ontology LLM property kinds require domain+range inside the quote."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_discovery import _llm_candidates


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
async def test_property_kept_when_domain_range_in_quote(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    quote = "Escrow Analysis applies Shortage when balance is low."
    section = {
        "page_id": "1",
        "section_key": "1#root",
        "title": "Analysis",
        "text": f"Intro.\n{quote}\nOutro.",
        "section_hash": "h1",
    }

    class _Chat:
        async def complete(self, *a: object, **k: object) -> object:
            return type(
                "R",
                (),
                {
                    "content": (
                        '[{"kind":"object_property","label":"applies",'
                        '"domain":"Escrow Analysis","range":"Shortage",'
                        '"quote":"' + quote + '"}]'
                    )
                },
            )()

    monkeypatch.setattr(
        "packages.eakg.ontology_discovery.get_chat_provider", lambda: _Chat()
    )
    cands, stats = await _llm_candidates("escrow", section, file_store)
    assert stats["llm_kept"] == 1
    assert cands[0]["kind"] == "object_property"
    assert cands[0]["relation"]["domain"] == "escrow analysis"
    assert cands[0]["relation"]["range"] == "shortage"


@pytest.mark.asyncio
async def test_property_dropped_when_domain_not_in_quote(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    quote = "The analysis applies the shortage rule."
    section = {
        "page_id": "1",
        "section_key": "1#root",
        "title": "Analysis",
        "text": quote,
        "section_hash": "h2",
    }

    class _Chat:
        async def complete(self, *a: object, **k: object) -> object:
            return type(
                "R",
                (),
                {
                    "content": (
                        '[{"kind":"object_property","label":"applies",'
                        '"domain":"Escrow Analysis","range":"Shortage",'
                        '"quote":"' + quote + '"}]'
                    )
                },
            )()

    monkeypatch.setattr(
        "packages.eakg.ontology_discovery.get_chat_provider", lambda: _Chat()
    )
    cands, stats = await _llm_candidates("escrow", section, file_store)
    assert cands == []
    assert stats["llm_dropped_ungrounded"] >= 1
