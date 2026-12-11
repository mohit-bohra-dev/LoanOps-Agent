"""Example tests for batch compatibility validation, layer gates, and busy gates."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.common.providers.issue_tracker import FixtureIssueTrackerProvider
from packages.common.providers.scm import FixtureScmProvider
from packages.eakg import ontology_review
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ingest.sources import create_source, validate_source
from packages.eakg.ingest.validate import validate_batch
from packages.eakg.ontology_review import register_domain
from packages.eakg.semantic.state import semantic_repository_id, signature
from packages.eakg.registry import RepositoryRegistry


def _setup(tmp_path: Path) -> tuple[FileEakgArtifactStore, RepositoryRegistry]:
    reg_path = tmp_path / "repositories.yaml"
    arts = FileEakgArtifactStore(tmp_path / "store", registry_path=reg_path)
    arts.ensure_schema()
    reg = RepositoryRegistry(reg_path, artifact_store=arts)
    reg.register(repository_id="escrow", application="escrow", git_url="https://gitlab.local/escrow.git")
    return arts, reg


async def test_validate_batch_gates_and_param_derivation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path(__file__).resolve().parents[5]
    arts, reg = _setup(tmp_path)
    tracker = FixtureIssueTrackerProvider(root / "data/fixtures/jira")
    scm = FixtureScmProvider(root / "data/fixtures/gitlab")

    s_jira = create_source(arts, {"kind": "jira_issue", "reference": "ESC-101"})
    await validate_source(arts, s_jira["source_id"], issue_tracker=tracker, scm=scm, registry=reg)

    s_repo = create_source(arts, {"kind": "gitlab_repo", "reference": "escrow"})
    await validate_source(arts, s_repo["source_id"], issue_tracker=tracker, scm=scm, registry=reg)

    # 1. Compatible pair -> executable=True, params derived
    ok_rep = validate_batch(
        arts,
        domain="escrow",
        source_ids=[s_jira["source_id"]],
        pipeline_ids=["past_experience_ingest"],
    )
    assert ok_rep["executable"] is True
    assert ok_rep["params"]["issue_keys"] == ["ESC-101"]
    assert ok_rep["params"]["domain"] == "escrow"

    # 2. Incompatible pair (jira_issue + code_to_engineering_kg) -> blocked with reason
    bad_pair = validate_batch(
        arts,
        domain="escrow",
        source_ids=[s_jira["source_id"]],
        pipeline_ids=["code_to_engineering_kg"],
    )
    assert bad_pair["executable"] is False
    assert bad_pair["pairs"][0]["ok"] is False
    assert "gitlab_repo" in bad_pair["pairs"][0]["reason"]

    # 3. Unmet approved layer gate (semantic_taxonomy requires vocabulary)
    unmet_layer = validate_batch(
        arts,
        domain="escrow",
        source_ids=[s_repo["source_id"]],
        pipeline_ids=["semantic_taxonomy"],
    )
    assert unmet_layer["executable"] is False
    assert unmet_layer["layers"] == [
        {
            "pipeline_id": "semantic_taxonomy",
            "layer": "vocabulary",
            "ok": False,
            "reason": "pipeline semantic_taxonomy requires approved 'vocabulary' layer in domain 'escrow'",
        }
    ]

    # Seed approved vocabulary term via governance decide -> layer gate passes
    monkeypatch.setattr(ontology_review, "get_eakg_artifact_store", lambda *a, **k: arts)
    register_domain(arts, "escrow")
    sig = signature("escrow", "pref_term", "Escrow Cushion")
    arts.append_proposal(
        semantic_repository_id("escrow", "vocabulary"),
        {
            "candidate_id": sig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "pref_term",
            "label": "Escrow Cushion",
            "signature": sig,
            "evidence": [{"page_id": "p1", "quote": "Escrow Cushion definition", "quote_hash": "h1"}],
        },
    )
    ontology_review.decide(
        sig, "approve", reviewer="steward", expected_revision=0, domain="escrow"
    )
    met_layer = validate_batch(
        arts,
        domain="escrow",
        source_ids=[s_repo["source_id"]],
        pipeline_ids=["semantic_taxonomy"],
    )
    assert met_layer["layers"] == [{"pipeline_id": "semantic_taxonomy", "layer": "vocabulary", "ok": True}]

    # 4. Busy pipeline gate blocks when active run exists in ledger
    arts.put_pipeline_run(
        "run_busy_1",
        "past_experience_ingest",
        {"status": "running", "params": {}},
    )
    busy_rep = validate_batch(
        arts,
        domain="escrow",
        source_ids=[s_jira["source_id"]],
        pipeline_ids=["past_experience_ingest"],
    )
    assert busy_rep["executable"] is False
    assert busy_rep["busy"] == [
        {"pipeline_id": "past_experience_ingest", "active_run_id": "run_busy_1"}
    ]
