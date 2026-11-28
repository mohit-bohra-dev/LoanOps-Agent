"""M1a: steward-only statuses cannot be written on proposals without decide."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from packages.eakg.artifact_store import (
    FileEakgArtifactStore,
    PostgresEakgArtifactStore,
    _split_sql_statements,
)
from packages.eakg.ontology_review import decide
from packages.eakg.proposal_integrity import (
    ProposalIntegrityError,
    assert_proposal_writable,
    audit_forbidden_proposal_statuses,
    audit_store_proposals,
)
from packages.eakg.semantic.state import signature


def test_split_sql_preserves_plpgsql_body() -> None:
    sql = (
        "CREATE OR REPLACE FUNCTION f()\n"
        "RETURNS trigger\n"
        "LANGUAGE plpgsql\n"
        "AS $$\n"
        "BEGIN\n"
        "  IF true THEN\n"
        "    RAISE EXCEPTION 'x';\n"
        "  END IF;\n"
        "  RETURN NEW;\n"
        "END;\n"
        "$$;\n"
        "SELECT 1;\n"
    )
    parts = _split_sql_statements(sql)
    assert len(parts) == 2
    assert "RAISE EXCEPTION" in parts[0]
    assert parts[1].startswith("SELECT 1")


def test_assert_proposal_writable_rejects_steward_status() -> None:
    with pytest.raises(ProposalIntegrityError):
        assert_proposal_writable({"status": "approved", "label": "X"})
    with pytest.raises(ProposalIntegrityError):
        assert_proposal_writable({"status": "modified", "label": "X"})
    assert_proposal_writable({"status": "proposed", "label": "X"})
    assert_proposal_writable({"label": "X"})  # missing → proposed path OK


def test_audit_reports_without_mutating() -> None:
    rows = [
        {"candidate_id": "a", "status": "proposed"},
        {"candidate_id": "b", "status": "approved", "label": "Bad"},
    ]
    findings = audit_forbidden_proposal_statuses(rows, repository_id="semantic:vocabulary:escrow")
    assert len(findings) == 1
    assert findings[0]["candidate_id"] == "b"
    assert rows[1]["status"] == "approved"  # unchanged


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


def test_file_append_proposal_rejects_approved(file_store: FileEakgArtifactStore) -> None:
    with pytest.raises(ProposalIntegrityError):
        file_store.append_proposal(
            "semantic:vocabulary:escrow",
            {"status": "approved", "label": "Shortage", "candidate_id": "x"},
        )
    assert file_store.read_proposals("semantic:vocabulary:escrow") == []


def test_file_decide_approve_still_works(file_store: FileEakgArtifactStore) -> None:
    from packages.eakg.ontology_review import register_domain
    from packages.eakg.semantic.release import rebuild
    from packages.eakg.semantic.state import semantic_repository_id

    domain = "escrow"
    label = "Shortage"
    sig = signature(domain, "concept", label, layer="vocabulary")
    file_store.append_proposal(
        semantic_repository_id(domain, "vocabulary"),
        {
            "candidate_id": sig,
            "signature": sig,
            "domain": domain,
            "layer": "vocabulary",
            "kind": "concept",
            "label": label,
            "pref_label": label,
            "normalized_label": "shortage",
            "status": "proposed",
            "proposed_by": "structural",
            "evidence": [],
        },
    )
    register_domain(file_store, domain)
    out = decide(
        sig,
        "approve",
        reviewer="steward",
        expected_revision=0,
        domain=domain,
        arts=file_store,
    )
    assert out.get("status") == "approved"
    decisions = file_store.read_decisions()
    assert any(
        d.get("action") == "approve" and d.get("candidate_id") == sig for d in decisions
    )
    props = file_store.read_proposals(semantic_repository_id(domain, "vocabulary"))
    assert all(p.get("status") != "approved" for p in props)
    states = rebuild(file_store, domain, layer="vocabulary")
    assert states[sig].status == "approved"


def test_audit_store_api(file_store: FileEakgArtifactStore) -> None:
    # Pre-seed a violating row via raw file write (simulates legacy data).
    path = (
        file_store.pg
        / "proposals"
        / f"{file_store._safe_repo_filename('semantic:vocabulary:escrow')}.jsonl"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"candidate_id": "legacy", "status": "approved", "label": "Old"})
        + "\n",
        encoding="utf-8",
    )
    report = audit_store_proposals(
        file_store.read_proposals, ["semantic:vocabulary:escrow"]
    )
    assert report["violation_count"] == 1
    assert report["action"] == "report_only_no_mutation"


def _postgres_dsn() -> str | None:
    return (
        os.environ.get("EAKG_STORE__DSN")
        or os.environ.get("VOCAB_M1A_PG_DSN")
        or os.environ.get("VECTOR_STORE__PGVECTOR_DSN")
        or ""
    ).strip() or None


@pytest.mark.asyncio
async def test_postgres_trigger_rejects_approved_status() -> None:
    dsn = _postgres_dsn()
    if not dsn:
        pytest.skip("No Postgres DSN (EAKG_STORE__DSN / VOCAB_M1A_PG_DSN)")
    import asyncpg
    from packages.eakg.artifact_store import normalize_asyncpg_dsn

    store = PostgresEakgArtifactStore(dsn)
    store.ensure_schema()

    # (c) Artifact store API cannot bypass — Python guard fires first.
    with pytest.raises(ProposalIntegrityError):
        store.append_proposal(
            "semantic:vocabulary:m1a",
            {"status": "approved", "label": "X", "candidate_id": "api"},
        )

    # (a) Direct DB write fails at the trigger (bypasses Python).
    conn = await asyncpg.connect(normalize_asyncpg_dsn(dsn))
    try:
        with pytest.raises((asyncpg.CheckViolationError, asyncpg.RaiseError)) as ei:
            await conn.execute(
                """
                INSERT INTO eakg_proposals (repository_id, payload)
                VALUES ($1, $2::jsonb)
                """,
                "semantic:vocabulary:m1a",
                json.dumps(
                    {"status": "approved", "label": "Direct", "candidate_id": "db"}
                ),
            )
        assert "approved" in str(ei.value).lower() or "steward" in str(ei.value).lower()
    finally:
        await conn.close()
