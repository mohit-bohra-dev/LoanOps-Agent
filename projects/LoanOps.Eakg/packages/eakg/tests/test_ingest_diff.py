"""Example tests for batch knowledge diff bucket classification, release anchoring, and sub-totals."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from packages.common.providers.issue_tracker import FixtureIssueTrackerProvider
from packages.common.providers.scm import FixtureScmProvider
from packages.common.settings import EakgConfig, EakgStoreConfig, Settings
from packages.eakg import ontology_review, review as eakg_review
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ingest.batches import create_batch, start_batch
from packages.eakg.ingest.diff import compute_batch_diff
from packages.eakg.ingest.sources import create_source, validate_source
from packages.eakg.models import Proposal
from packages.eakg.registry import RepositoryRegistry
from packages.eakg.semantic import release as sem_release
from packages.eakg.semantic.state import semantic_repository_id, signature
from packages.eakg.store import ShardStore


async def test_batch_diff_release_anchor_reject_and_subtotals(
    tmp_path: Path, monkeypatch: Any
) -> None:
    root = Path(__file__).resolve().parents[5]
    shard_dir = tmp_path / "store"
    reg_path = tmp_path / "repositories.yaml"
    arts = FileEakgArtifactStore(shard_dir, registry_path=reg_path)
    arts.ensure_schema()
    reg = RepositoryRegistry(reg_path, artifact_store=arts)
    reg.register(repository_id="fees", application="fees", git_url="https://gitlab.local/fees.git")
    store = ShardStore(shard_dir, artifact_store=arts)
    store.ensure_layout()
    cfg = Settings(
        eakg=EakgConfig(registry_path=str(reg_path), shard_dir=str(shard_dir)),
        eakg_store=EakgStoreConfig(backend="file", file_shard_dir=str(shard_dir)),
    )

    monkeypatch.setattr(ontology_review, "get_eakg_artifact_store", lambda *a, **k: arts)
    monkeypatch.setattr(sem_release, "get_eakg_artifact_store", lambda *a, **k: arts)

    # Seed semantic candidate, approve, and publish v0.1.0 BEFORE batch creation
    sem_release.register_domain(arts, "escrow")
    sig_matched = signature("escrow", "pref_term", "Escrow Account", layer="vocabulary")
    sig_updated = signature("escrow", "pref_term", "Annual Cushion", layer="vocabulary")
    for sig_val, lbl, quote in (
        (sig_matched, "Escrow Account", "Escrow Account holds funds."),
        (sig_updated, "Annual Cushion", "Annual Cushion buffer."),
    ):
        arts.append_proposal(
            semantic_repository_id("escrow", "vocabulary"),
            {
                "candidate_id": sig_val,
                "domain": "escrow",
                "layer": "vocabulary",
                "kind": "pref_term",
                "label": lbl,
                "signature": sig_val,
                "definition": quote,
                "definitions": [{"context": {"scope": "global"}, "text": quote, "status": "proposed"}],
                "evidence": [{"page_id": "p1", "section_key": "s1", "quote": quote}],
            },
        )
        ontology_review.decide(
            sig_val, "approve", reviewer="steward", expected_revision=0, domain="escrow"
        )
    pub = sem_release.publish("escrow", reviewer="steward", arts=arts, strict_definitions=False)
    assert pub["version"] == "0.1.0"

    # Seed doc_url + repo sources
    arts.put_kv(
        "docs.crawl_manifest",
        {
            "crawl_hash": "h1",
            "pages": {
                "p1": {
                    "path": "SC/p1.md",
                    "space_key": "SC",
                    "source_url": "https://pennymac.atlassian.net/wiki/spaces/SC/pages/1/P1",
                }
            },
        },
    )
    tracker = FixtureIssueTrackerProvider(root / "data/fixtures/jira")
    scm = FixtureScmProvider(root / "data/fixtures/gitlab")
    s_doc = create_source(
        arts, {"kind": "doc_url", "reference": "https://pennymac.atlassian.net/wiki/spaces/SC/pages/1/P1"}
    )
    await validate_source(arts, s_doc["source_id"], issue_tracker=tracker, scm=scm, registry=reg, settings=cfg)
    s_repo = create_source(arts, {"kind": "gitlab_repo", "reference": "fees"})
    await validate_source(arts, s_repo["source_id"], issue_tracker=tracker, scm=scm, registry=reg, settings=cfg)

    batch = create_batch(
        arts,
        domain="escrow",
        source_ids=[s_doc["source_id"], s_repo["source_id"]],
        pipeline_ids=["semantic_vocabulary", "capability_proposals"],
    )
    assert batch["active_semantic_version"] == "0.1.0"

    # Modify sig_updated after batch creation + add new semantic term + add 2 EAKG proposals (1 rejected)
    ontology_review.decide(
        sig_updated,
        "modify",
        reviewer="steward",
        expected_revision=1,
        domain="escrow",
        patch={"definition": "Updated cushion rule."},
    )
    sig_new = signature("escrow", "pref_term", "Tax Disbursement", layer="vocabulary")
    arts.append_proposal(
        semantic_repository_id("escrow", "vocabulary"),
        {
            "candidate_id": sig_new,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "pref_term",
            "label": "Tax Disbursement",
            "signature": sig_new,
            "evidence": [{"page_id": "p1", "section_key": "s2", "quote": "Tax Disbursement schedule"}],
        },
    )

    p1 = Proposal(
        proposal_id="prop_keep",
        kind="capability_label",
        repository_id="fees",
        content_hash="h_keep",
        payload={"label": "List fees", "operation_key": "fees|GET|/api/fees"},
        confidence=0.8,
        evidence_refs=["fees|GET|/api/fees"],
        status="pending_review",
        created_at="2099-01-01T00:00:00Z",
    )
    p2 = Proposal(
        proposal_id="prop_drop",
        kind="capability_label",
        repository_id="fees",
        content_hash="h_drop",
        payload={"label": "Old fee", "operation_key": "fees|GET|/api/old"},
        confidence=0.5,
        evidence_refs=["fees|GET|/api/old"],
        status="pending_review",
        created_at="2099-01-01T00:00:00Z",
    )
    store.append_proposal("fees", p1.to_dict())
    store.append_proposal("fees", p2.to_dict())
    eakg_review.decide(store, proposal_id="prop_drop", decision="rejected", reviewer="steward")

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
                "params": {"repository_ids": ["fees"], "issue_keys": [], "page_ids": ["p1"], "domain": "escrow"},
            },
        },
    )

    def _create_run(pid: str, params: dict[str, Any], *, triggered_by: str = "tester") -> str:
        rid = f"run_{pid}"
        arts.put_pipeline_run(rid, pid, {"status": "succeeded", "params": params})
        return rid

    start_batch(arts, batch["batch_id"], create_run_fn=_create_run, dispatch_fn=lambda _r: None)

    diff = await compute_batch_diff(arts, batch["batch_id"], settings=cfg)
    assert diff["active_semantic_version"] == "0.1.0"

    by_bucket_ids = {
        b: {row["item_id"] for row in diff["buckets"][b]}
        for b in ("new", "updated", "matched", "rejected")
    }
    assert sig_matched in by_bucket_ids["matched"]
    assert sig_updated in by_bucket_ids["updated"]
    assert sig_new in by_bucket_ids["new"]
    assert "prop_keep" in by_bucket_ids["new"]
    assert "prop_drop" in by_bucket_ids["rejected"]

    # Sub-total arithmetic check
    assert diff["totals"]["total"] == sum(
        diff["totals"][b] for b in ("new", "updated", "matched", "rejected")
    )
    for fam, sub in diff["by_family"].items():
        assert sub["total"] == sub["entities"] + sub["relationships"]
        assert sub["total"] == sub["new"] + sub["updated"] + sub["matched"] + sub["rejected"]
        for b in ("new", "updated", "matched", "rejected"):
            fam_rows = [r for r in diff["buckets"][b] if r["family"] == fam]
            assert len(fam_rows) == sub[b]
            for r in fam_rows:
                assert r["evidence_pointers"]
