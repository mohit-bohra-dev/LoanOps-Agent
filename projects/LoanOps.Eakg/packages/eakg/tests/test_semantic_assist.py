"""AI assist never publishes; drops ungrounded items."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.semantic.assist import run_semantic_assist, structural_findings
from packages.eakg.semantic.state import semantic_repository_id, signature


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
async def test_assist_never_calls_publish(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    file_store.put_kv(
        "docs.crawl_manifest",
        {
            "pages": {
                "1": {
                    "path": "escrow/a.md",
                    "title": "Escrow",
                    "version": "1",
                    "space_key": "SC",
                }
            }
        },
    )
    file_store.put_sop_page(
        "escrow/a.md",
        "# Escrow\n\nEscrow Analysis covers shortage.\n",
    )

    publish_mock = MagicMock()
    decide_mock = MagicMock()
    monkeypatch.setattr("packages.eakg.ontology_review.publish", publish_mock)
    monkeypatch.setattr("packages.eakg.ontology_review.decide", decide_mock)

    class _Chat:
        async def complete(self, *a: object, **k: object) -> object:
            return type(
                "R",
                (),
                {
                    "content": (
                        '{"terms":[{"pref_label":"Escrow Analysis",'
                        '"definition":"annual review",'
                        '"quote":"Escrow Analysis covers shortage."}],'
                        '"hierarchy":[],"notes":["ok"]}'
                    )
                },
            )()

    monkeypatch.setattr(
        "packages.common.providers.factory.get_chat_provider", lambda: _Chat()
    )
    report = await run_semantic_assist({"domain": "escrow", "_arts": file_store})
    assert report["status"] == "ok"
    assert report["never_publishes"] is True
    assert report["proposals_written"] >= 1
    assert "hierarchy_skipped_unapproved" in report
    publish_mock.assert_not_called()
    decide_mock.assert_not_called()
    props = file_store.read_proposals(semantic_repository_id("escrow", "vocabulary"))
    assert props
    assert all(p.get("status") == "proposed" for p in props)
    # No approved vocab → hierarchy edges skipped (not written).
    taxo = file_store.read_proposals(semantic_repository_id("escrow", "taxonomy"))
    assert taxo == []


@pytest.mark.asyncio
async def test_ungrounded_dropped(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    file_store.put_kv(
        "docs.crawl_manifest",
        {
            "pages": {
                "1": {
                    "path": "escrow/a.md",
                    "title": "Escrow",
                    "version": "1",
                    "space_key": "SC",
                }
            }
        },
    )
    file_store.put_sop_page("escrow/a.md", "# Escrow\n\nOnly real text here.\n")

    class _Chat:
        async def complete(self, *a: object, **k: object) -> object:
            return type(
                "R",
                (),
                {
                    "content": (
                        '{"terms":[{"pref_label":"Fake Term",'
                        '"definition":"x","quote":"NOT IN SECTION"}],'
                        '"hierarchy":[],"notes":[]}'
                    )
                },
            )()

    monkeypatch.setattr(
        "packages.common.providers.factory.get_chat_provider", lambda: _Chat()
    )
    report = await run_semantic_assist({"domain": "escrow", "_arts": file_store})
    assert report["proposals_written"] == 0


def test_structural_findings_missing_def(file_store: FileEakgArtifactStore) -> None:
    from packages.eakg.ontology_review import decide
    from packages.eakg.semantic.release import rebuild

    sig = signature("escrow", "concept", "Shortage", layer="vocabulary")
    file_store.append_proposal(
        semantic_repository_id("escrow", "vocabulary"),
        {
            "candidate_id": sig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Shortage",
            "pref_label": "Shortage",
            "normalized_label": "shortage",
            "signature": sig,
            "status": "proposed",
            "source": "structural",
            "proposed_by": "alice",
            "definition": "",
            "evidence": [{"page_id": "1", "quote": "Shortage"}],
            "created_at": "t",
            "updated_at": "t",
        },
    )
    st = rebuild(file_store, "escrow", layer="vocabulary")[sig]
    decide(
        sig,
        "approve",
        reviewer="bob",
        expected_revision=st.revision,
        domain="escrow",
        arts=file_store,
    )
    findings = structural_findings("escrow", arts=file_store)
    assert any(f["kind"] == "missing_definition" for f in findings)
