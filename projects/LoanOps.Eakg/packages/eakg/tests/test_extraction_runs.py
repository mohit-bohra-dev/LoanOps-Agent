"""Vocabulary extraction run persistence (analysis artifacts)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.semantic.extraction_runs import (
    compare_run_to_gold,
    latest_run_dir,
    load_run_labels,
    write_extraction_run,
)
from packages.eakg.semantic.state import normalize_label, signature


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


def _cand(label: str, *, source: str = "structural", page_id: str = "1") -> dict:
    sig = signature("escrow", "concept", label, layer="vocabulary")
    return {
        "candidate_id": sig,
        "signature": sig,
        "label": label,
        "pref_label": label,
        "normalized_label": normalize_label(label),
        "kind": "concept",
        "source": source,
        "alt_labels": [],
        "definition": "",
        "label_generated": False,
        "composite_score": 1.0,
        "evidence": [
            {
                "page_id": page_id,
                "section_key": f"{page_id}#root",
                "quote": label,
                "source_type": "sop_page",
                "source_id": page_id,
            }
        ],
    }


def test_write_extraction_run_files_and_kv(
    file_store: FileEakgArtifactStore, tmp_path: Path
) -> None:
    runs_root = tmp_path / "runs"
    structural = [_cand("Escrow Analysis"), _cand("Purpose")]
    llm = [_cand("Shortage", source="llm")]
    report = write_extraction_run(
        domain="escrow",
        structural=structural,
        llm=llm,
        arts=file_store,
        run_id="test-run-1",
        runs_root=runs_root,
        page_ids=["1"],
        section_count=2,
        prompt_version="candidate-term-extraction-v2",
        scoring_version="termhood-v1",
        gold_grades={
            normalize_label("Escrow Analysis"): "term",
            normalize_label("Shortage"): "term",
        },
    )
    assert report["run_id"] == "test-run-1"
    run_dir = runs_root / "escrow" / "test-run-1"
    assert (run_dir / "meta.json").is_file()
    assert (run_dir / "summary.json").is_file()
    struct_lines = [
        ln
        for ln in (run_dir / "structural.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    llm_lines = [
        ln
        for ln in (run_dir / "llm.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert len(struct_lines) == 2
    assert len(llm_lines) == 1
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["run_id"] == "test-run-1"
    assert meta["counts"]["structural"] == 2
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["gold"]["gold_hit_count"] == 2

    blob = file_store.get_kv("semantic.vocab_extraction_run.escrow.test-run-1")
    assert isinstance(blob, dict)
    assert blob.get("run_id") == "test-run-1"
    index = file_store.get_kv("semantic.vocab_extraction_runs.escrow")
    assert isinstance(index, dict)
    assert any(r.get("run_id") == "test-run-1" for r in (index.get("runs") or []))


def test_compare_run_to_gold_hit() -> None:
    grades = {
        normalize_label("Escrow Analysis"): "term",  # type: ignore[dict-item]
        normalize_label("Shortage"): "term",  # type: ignore[dict-item]
    }
    out = compare_run_to_gold(
        ["Escrow Analysis", "Purpose", "Shortage"],
        grades,  # type: ignore[arg-type]
    )
    assert out["gold_hit_count"] == 2
    assert normalize_label("Escrow Analysis") in out["gold_hits"]
    assert out["n_labels"] == 3


@pytest.mark.asyncio
async def test_save_extraction_run_false_skips_files(
    file_store: FileEakgArtifactStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from packages.eakg.semantic import vocabulary as vocab

    body = "# Escrow Analysis\n\nEscrow Analysis: yearly review of escrow.\n"
    file_store.put_sop_page("confluence/escrow/t.md", body)
    file_store.put_kv(
        "docs.crawl_manifest",
        {
            "pages": {
                "99": {
                    "path": "confluence/escrow/t.md",
                    "title": "Escrow Analysis",
                    "space_key": "SC",
                    "version": "1",
                }
            }
        },
    )

    class _NoChat:
        async def complete(self, *a: object, **k: object) -> object:
            raise RuntimeError("no llm")

    class _NoEmb:
        async def embed(self, text: str) -> object:
            return type("R", (), {"vector": [1.0, 0.0]})()

        async def embed_batch(self, texts: list[str]) -> list[object]:
            return [type("R", (), {"vector": [1.0, 0.0]})() for _ in texts]

    monkeypatch.setattr(vocab, "get_chat_provider", lambda: _NoChat())
    monkeypatch.setattr(vocab, "get_embedding_provider", lambda: _NoEmb())

    runs_root = tmp_path / "runs_skip"
    # Force write_extraction_run to use tmp if somehow called — assert not called via flag.
    called: list[str] = []

    def _boom(**kwargs: object) -> dict:
        called.append("yes")
        raise AssertionError("write_extraction_run should not run")

    monkeypatch.setattr(
        "packages.eakg.semantic.extraction_runs.write_extraction_run", _boom
    )

    report = await vocab.run_vocabulary_discovery(
        {
            "domain": "escrow",
            "max_sections": 5,
            "save_extraction_run": False,
            "self_verify": False,
            "_arts": file_store,
        }
    )
    assert report["status"] == "ok"
    assert "extraction_run_id" not in report
    assert called == []
    assert not runs_root.exists() or not any(runs_root.rglob("meta.json"))


@pytest.mark.asyncio
async def test_vocab_discovery_writes_run(
    file_store: FileEakgArtifactStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from packages.eakg.semantic import extraction_runs as er
    from packages.eakg.semantic import vocabulary as vocab

    body = (
        "# Escrow Analysis\n\n"
        "Escrow Analysis: yearly review.\n"
        "Unpaid Principal Balance (UPB) is tracked.\n"
    )
    file_store.put_sop_page("confluence/escrow/t.md", body)
    file_store.put_kv(
        "docs.crawl_manifest",
        {
            "pages": {
                "88": {
                    "path": "confluence/escrow/t.md",
                    "title": "Escrow Analysis",
                    "space_key": "SC",
                    "version": "1",
                }
            }
        },
    )
    file_store.put_kv(
        "semantic.vocab_gold.escrow",
        {
            "grades": {
                normalize_label("Escrow Analysis"): "term",
                normalize_label("Unpaid Principal Balance"): "term",
            }
        },
    )

    class _NoChat:
        async def complete(self, *a: object, **k: object) -> object:
            raise RuntimeError("no llm")

    class _NoEmb:
        async def embed(self, text: str) -> object:
            return type("R", (), {"vector": [1.0, 0.0]})()

        async def embed_batch(self, texts: list[str]) -> list[object]:
            return [type("R", (), {"vector": [1.0, 0.0]})() for _ in texts]

    monkeypatch.setattr(vocab, "get_chat_provider", lambda: _NoChat())
    monkeypatch.setattr(vocab, "get_embedding_provider", lambda: _NoEmb())

    runs_root = tmp_path / "runs_ok"
    monkeypatch.setattr(er, "default_runs_root", lambda: runs_root)

    report = await vocab.run_vocabulary_discovery(
        {
            "domain": "escrow",
            "max_sections": 10,
            "save_extraction_run": True,
            "self_verify": False,
            "_arts": file_store,
        }
    )
    assert report["status"] == "ok"
    assert report.get("extraction_run_id")
    run_id = str(report["extraction_run_id"])
    run_dir = runs_root / "escrow" / run_id
    assert (run_dir / "meta.json").is_file()
    assert (run_dir / "structural.jsonl").is_file()
    assert (run_dir / "llm.jsonl").is_file()
    assert (run_dir / "summary.json").is_file()
    labels = load_run_labels(run_dir)
    assert any("escrow analysis" in normalize_label(x) for x in labels)
    latest = latest_run_dir("escrow", runs_root=runs_root)
    assert latest == run_dir
