"""Example tests for Knowledge Ingestion Studio pipeline catalog additions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from packages.common.providers.issue_tracker import FixtureIssueTrackerProvider
from packages.common.providers.scm import FixtureScmProvider
from packages.common.providers.testing import FakeGraphStore
from packages.common.settings import EakgConfig, IssueTrackerConfig, ScmConfig, Settings
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.models import RepoInterface
from packages.eakg.registry import RepositoryRegistry
from packages.eakg.store import ShardStore
from packages.pipelines import catalog
from packages.pipelines.catalog import PIPELINES


def test_six_extraction_families_and_existing_specs_preserved() -> None:
    expected_new = {
        "past_experience_ingest",
        "capability_proposals",
        "relationship_discovery",
        "process_extraction",
    }
    expected_existing = {
        "code_to_engineering_kg",
        "semantic_vocabulary",
        "semantic_metadata_schema",
        "semantic_taxonomy",
        "semantic_thesaurus",
        "semantic_ontology",
        "sop_to_knowledge_graph",
        "openapi_to_api_index",
        "eakg_sync_nightly",
        "code_to_eakg",
        "crawl_confluence_spaces",
    }
    assert expected_new.issubset(PIPELINES)
    assert expected_existing.issubset(PIPELINES)

    for pid in expected_new:
        spec = PIPELINES[pid]
        assert spec.pipeline_id == pid
        assert spec.long_running is True
        assert spec.downstream == ()

    # Existing spec invariants preserved
    assert PIPELINES["code_to_engineering_kg"].default_params == {"repository_id": None}
    assert PIPELINES["code_to_engineering_kg"].downstream == ()
    assert PIPELINES["code_to_engineering_kg"].requires_approved_layers == ()
    assert PIPELINES["semantic_taxonomy"].requires_approved_layers == ("vocabulary",)
    assert PIPELINES["semantic_thesaurus"].requires_approved_layers == ("vocabulary",)
    assert PIPELINES["semantic_ontology"].requires_approved_layers == ("vocabulary",)
    assert PIPELINES["sop_to_knowledge_graph"].requires_approved_layers == ("ontology",)
    assert PIPELINES["sop_to_knowledge_graph"].downstream == ("ontology_to_concept_embeddings",)
    assert PIPELINES["crawl_confluence_spaces"].downstream == (
        "sop_to_link_graph",
        "sop_to_doc_embeddings",
    )


@pytest.mark.asyncio
async def test_past_experience_ingest_fixture_report(monkeypatch: pytest.MonkeyPatch) -> None:
    root = Path(__file__).resolve().parents[5]
    gs = FakeGraphStore()
    monkeypatch.setattr(
        catalog,
        "get_issue_tracker_provider",
        lambda: FixtureIssueTrackerProvider(root / "data/fixtures/jira"),
    )
    monkeypatch.setattr(
        catalog,
        "get_scm_provider",
        lambda: FixtureScmProvider(root / "data/fixtures/gitlab"),
    )
    monkeypatch.setattr(catalog, "get_graph_store", lambda: gs)

    report = await PIPELINES["past_experience_ingest"].entrypoint(
        {"issue_keys": ["ESC-101", "MISSING-999"]}
    )
    assert report["status"] == "ok"
    assert report["issues"] == 1
    assert report["root_causes"] == 1


@pytest.mark.asyncio
async def test_capability_proposals_and_unknown_repo_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path(__file__).resolve().parents[5]
    shard_dir = tmp_path / "store"
    reg_path = tmp_path / "repositories.yaml"
    arts = FileEakgArtifactStore(shard_dir, registry_path=reg_path)
    arts.ensure_schema()
    reg = RepositoryRegistry(reg_path, artifact_store=arts)
    reg.register(repository_id="fees", application="fees", git_url="https://example.invalid/fees.git")
    store = ShardStore(shard_dir / "GraphDb", artifact_store=arts)
    store.write_interface(
        RepoInterface(
            repository_id="fees",
            application_id="fees",
            commit_sha="abc123",
            operations=[
                {"method": "GET", "path": "/api/fees", "action": "ListFees", "key": "fees|GET|/api/fees"}
            ],
        )
    )

    monkeypatch.setattr(catalog, "eakg_runtime", lambda *_a, **_kw: (reg, store, arts))
    monkeypatch.setattr(
        catalog,
        "get_settings",
        lambda: Settings(
            eakg=EakgConfig(registry_path=str(reg_path), shard_dir=str(shard_dir)),
            issue_tracker=IssueTrackerConfig(fixtures_dir=str(root / "data/fixtures/jira")),
            scm=ScmConfig(fixtures_dir=str(root / "data/fixtures/gitlab")),
        ),
    )

    # Unknown repo in batch must fail without proposing for 'fees'
    bad = await PIPELINES["capability_proposals"].entrypoint(
        {"repository_ids": ["fees", "unknown_repo"]}
    )
    assert bad["status"] == "failed"
    assert "unknown_repo" in bad["error"]
    assert store.read_proposals("fees") == []

    # Missing required repository_ids must fail
    missing = await PIPELINES["capability_proposals"].entrypoint({})
    assert missing["status"] == "failed"
    assert "repository_ids" in missing["error"]

    # Valid repository_ids succeeds
    ok = await PIPELINES["capability_proposals"].entrypoint({"repository_ids": ["fees"]})
    assert ok["status"] == "ok"
    assert ok["proposals_created"] == 1
    assert ok["by_repository"] == {"fees": 1}


@pytest.mark.asyncio
async def test_relationship_discovery_pending_only_and_unknown_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path(__file__).resolve().parents[5]
    shard_dir = tmp_path / "store"
    reg_path = tmp_path / "repositories.yaml"
    arts = FileEakgArtifactStore(shard_dir, registry_path=reg_path)
    arts.ensure_schema()
    reg = RepositoryRegistry(reg_path, artifact_store=arts)
    reg.register(repository_id="fees", application="fees", git_url="https://example.invalid/fees.git")
    reg.register(
        repository_id="loanservices",
        application="loanservices",
        git_url="https://example.invalid/loanservices.git",
    )
    store = ShardStore(shard_dir, artifact_store=arts)
    store.ensure_layout()
    store.write_interface(
        RepoInterface(
            repository_id="fees",
            application_id="fees",
            commit_sha="c1",
            packages=[{"package_id": "PNMAC.LoanServices.Client", "project": "Fees.csproj"}],
        )
    )
    store.write_interface(
        RepoInterface(
            repository_id="loanservices",
            application_id="loanservices",
            commit_sha="c2",
            operations=[{"method": "GET", "path": "/api/loans", "action": "GetLoans"}],
        )
    )
    gs = FakeGraphStore()
    taac = root / "data/eakg/fixtures/taac-client-config.redacted.json"

    monkeypatch.setattr(catalog, "eakg_runtime", lambda *_a, **_kw: (reg, store, arts))
    monkeypatch.setattr(catalog, "get_graph_store", lambda: gs)
    monkeypatch.setattr(
        catalog,
        "get_settings",
        lambda: Settings(
            eakg=EakgConfig(
                registry_path=str(reg_path),
                shard_dir=str(shard_dir),
                taac_fixture_path=str(taac),
            )
        ),
    )

    bad = await PIPELINES["relationship_discovery"].entrypoint({"repository_ids": ["nope"]})
    assert bad["status"] == "failed"
    assert "nope" in bad["error"]

    ok = await PIPELINES["relationship_discovery"].entrypoint({"repository_ids": ["fees"]})
    assert ok["status"] == "ok"
    assert ok["review_status"] == "pending_review"
    assert ok["relationships"] >= 1
    res = await gs.query(
        "PREFIX loanops: <https://loanops.local/ontology/> "
        "SELECT ?st WHERE { GRAPH ?g { ?s a loanops:CrossAppRelationship ; loanops:hasReviewStatus ?st . } }"
    )
    statuses = {b["st"]["value"] for b in res["results"]["bindings"]}
    assert statuses == {"pending_review"}


@pytest.mark.asyncio
async def test_process_extraction_fixture_report_and_unknown_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path(__file__).resolve().parents[5]
    shard_dir = tmp_path / "store"
    reg_path = tmp_path / "repositories.yaml"
    arts = FileEakgArtifactStore(shard_dir, registry_path=reg_path)
    arts.ensure_schema()
    reg = RepositoryRegistry(reg_path, artifact_store=arts)
    store = ShardStore(shard_dir, artifact_store=arts)
    gs = FakeGraphStore()
    fix_dir = root / "projects/LoanOps.Eakg/packages/eakg/tests/fixtures/process"
    maps_dir = root / "data/process_kg/maps"

    monkeypatch.setattr(catalog, "eakg_runtime", lambda *_a, **_kw: (reg, store, arts))
    monkeypatch.setattr(catalog, "get_graph_store", lambda: gs)

    bad = await PIPELINES["process_extraction"].entrypoint(
        {
            "names": ["does_not_exist"],
            "fixture_dir": str(fix_dir),
            "maps_dir": str(maps_dir),
        }
    )
    assert bad["status"] == "failed"
    assert "does_not_exist" in bad["error"]

    ok = await PIPELINES["process_extraction"].entrypoint(
        {
            "names": ["efta_sensitive"],
            "domain": "escrow",
            "fixture_dir": str(fix_dir),
            "maps_dir": str(maps_dir),
            "write_graph": True,
        }
    )
    assert ok["status"] == "ok"
    assert ok["process_count"] == 1
    assert ok["processes"] == ["efta_sensitive"]
    assert ok["graph_load"]["review_status"] == "pending_review"
    proposal = json.loads(Path(ok["proposal_path"]).read_text(encoding="utf-8"))
    assert proposal["review_status"] == "pending_review"
    assert arts.get_kv("process_kg.proposal.escrow") is not None
