"""Tests for batch-scoped read-only review aggregation across all knowledge families."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from packages.common.providers.issue_tracker import FixtureIssueTrackerProvider
from packages.common.providers.scm import FixtureScmProvider
from packages.common.providers.testing import FakeGraphStore
from packages.common.settings import EakgConfig, EakgStoreConfig, Settings
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.capability_proposals import propose_for_repo
from packages.eakg.ingest.batches import create_batch, start_batch, validate_and_store_batch
from packages.eakg.ingest.review import list_batch_review
from packages.eakg.ingest.sources import create_source, validate_source
from packages.eakg.models import RepoInterface
from packages.eakg.onboard import rebuild_cross_app
from packages.eakg.past_experience import ingest_past_experience
from packages.eakg.process_graph import extract_bundle, load_processes, write_proposal
from packages.eakg.registry import RepositoryRegistry
from packages.eakg.semantic.state import semantic_repository_id, signature
from packages.eakg.store import ShardStore


async def test_batch_review_all_families_evidence_and_read_only(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[5]
    shard_dir = tmp_path / "store"
    reg_path = tmp_path / "repositories.yaml"
    arts = FileEakgArtifactStore(shard_dir, registry_path=reg_path)
    arts.ensure_schema()
    reg = RepositoryRegistry(reg_path, artifact_store=arts)
    reg.register(repository_id="fees", application="fees", git_url="https://gitlab.local/fees.git")
    reg.register(
        repository_id="loanservices",
        application="loanservices",
        git_url="https://gitlab.local/loanservices.git",
    )
    store = ShardStore(shard_dir, artifact_store=arts)
    store.ensure_layout()
    store.write_interface(
        RepoInterface(
            repository_id="fees",
            application_id="fees",
            commit_sha="c1",
            operations=[
                {"method": "GET", "path": "/api/fees", "action": "ListFees", "key": "fees|GET|/api/fees"}
            ],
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
    tracker = FixtureIssueTrackerProvider(root / "data/fixtures/jira")
    scm = FixtureScmProvider(root / "data/fixtures/gitlab")
    taac = root / "data/eakg/fixtures/taac-client-config.redacted.json"
    cfg = Settings(
        eakg=EakgConfig(
            registry_path=str(reg_path),
            shard_dir=str(shard_dir),
            taac_fixture_path=str(taac),
        ),
        eakg_store=EakgStoreConfig(backend="file", file_shard_dir=str(shard_dir)),
    )

    arts.put_kv(
        "docs.crawl_manifest",
        {
            "crawl_hash": "h1",
            "pages": {
                "4474339419": {
                    "path": "SC/efta.md",
                    "space_key": "SC",
                    "source_url": "https://pennymac.atlassian.net/wiki/spaces/SC/pages/4474339419/Paid+Ahead+EFTA+Sensitive+Analysis",
                }
            },
        },
    )

    s_jira = create_source(arts, {"kind": "jira_issue", "reference": "ESC-101"})
    await validate_source(arts, s_jira["source_id"], issue_tracker=tracker, scm=scm, registry=reg, settings=cfg)
    s_repo = create_source(arts, {"kind": "gitlab_repo", "reference": "fees"})
    await validate_source(arts, s_repo["source_id"], issue_tracker=tracker, scm=scm, registry=reg, settings=cfg)
    s_doc = create_source(
        arts,
        {
            "kind": "doc_url",
            "reference": "https://pennymac.atlassian.net/wiki/spaces/SC/pages/4474339419/Paid+Ahead+EFTA+Sensitive+Analysis",
        },
    )
    await validate_source(arts, s_doc["source_id"], issue_tracker=tracker, scm=scm, registry=reg, settings=cfg)

    # Run extractors for all families
    iface = store.read_interface("fees")
    assert iface is not None
    await propose_for_repo(iface, store, use_llm=False)
    await rebuild_cross_app(reg, store, settings=cfg, force=True, graph_store=gs, pending_review_only=True)
    await ingest_past_experience(tracker, scm, gs, issue_keys=["ESC-101"])

    fix_dir = root / "projects/LoanOps.Eakg/packages/eakg/tests/fixtures/process"
    maps_dir = root / "data/process_kg/maps"
    drafts, vals = extract_bundle(fix_dir, maps_dir, ["efta_sensitive"])
    pp = tmp_path / "escrow.proposal.json"
    write_proposal(pp, drafts, vals)
    arts.put_kv("process_kg.proposal.escrow", json.loads(pp.read_text(encoding="utf-8")))
    await load_processes(gs, drafts, vals)

    sem_sig = signature("escrow", "pref_term", "Escrow Shortage", layer="vocabulary")
    arts.append_proposal(
        semantic_repository_id("escrow", "vocabulary"),
        {
            "candidate_id": sem_sig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "pref_term",
            "label": "Escrow Shortage",
            "signature": sem_sig,
            "evidence": [{"page_id": "4474339419", "section_key": "sec1", "quote": "Escrow shortage occurs when..."}],
        },
    )

    batch = create_batch(
        arts,
        domain="escrow",
        source_ids=[s_jira["source_id"], s_repo["source_id"], s_doc["source_id"]],
        pipeline_ids=[
            "past_experience_ingest",
            "code_to_engineering_kg",
            "capability_proposals",
            "relationship_discovery",
            "process_extraction",
            "semantic_vocabulary",
        ],
    )
    # Force executable report for test batch linkage across multi-kind selection
    arts.put_kv(
        f"ingest.batches.{batch['batch_id']}",
        {
            **batch,
            "validation_report": {
                "executable": True,
                "sources": [],
                "pairs": [],
                "layers": [],
                "busy": [],
                "params": {"repository_ids": ["fees"], "issue_keys": ["ESC-101"], "page_ids": ["4474339419"], "domain": "escrow"},
            },
        },
    )

    def _create_run(pid: str, params: dict[str, Any], *, triggered_by: str = "tester") -> str:
        rid = f"run_{pid}"
        arts.put_pipeline_run(rid, pid, {"status": "succeeded", "params": params})
        return rid

    start_batch(arts, batch["batch_id"], create_run_fn=_create_run, dispatch_fn=lambda _r: None)
    before_decisions = list(arts.read_decisions())

    items = await list_batch_review(arts, batch["batch_id"], graph_store=gs, settings=cfg)
    families = {it["family"] for it in items}
    assert {
        "capability",
        "engineering",
        "relationship",
        "process",
        "past_experience",
        "semantic",
    }.issubset(families)

    for it in items:
        assert it["run_id"] is not None
        assert it["evidence"] or it["evidence_refs"], f"missing evidence on {it['item_id']}"

    past_rc = next(it for it in items if it["family"] == "past_experience" and it["kind"] == "root_cause")
    assert past_rc["source_span"]
    proc_step = next(it for it in items if it["family"] == "process" and it["item_type"] == "entity")
    assert proc_step["provenance"]["page_id"] == "4474339419"
    sem_item = next(it for it in items if it["family"] == "semantic")
    assert sem_item["decide_target"] == "semantic_candidate"

    # Read-only guarantee: no decisions or status mutations performed
    assert arts.read_decisions() == before_decisions
    assert all(p.get("status") == "pending_review" for p in arts.read_proposals("fees"))
