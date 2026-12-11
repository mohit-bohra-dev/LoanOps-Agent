"""Example tests for ingestion batch lifecycle, guards, run linkage, and ledger embedding."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from packages.common.providers.issue_tracker import FixtureIssueTrackerProvider
from packages.common.providers.scm import FixtureScmProvider
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ingest.batches import (
    BatchValidationError,
    create_batch,
    get_batch,
    list_batches,
    start_batch,
    validate_and_store_batch,
)
from packages.eakg.ingest.sources import create_source, validate_source
from packages.eakg.registry import RepositoryRegistry


def _setup(tmp_path: Path) -> tuple[FileEakgArtifactStore, RepositoryRegistry]:
    reg_path = tmp_path / "repositories.yaml"
    arts = FileEakgArtifactStore(tmp_path / "store", registry_path=reg_path)
    arts.ensure_schema()
    reg = RepositoryRegistry(reg_path, artifact_store=arts)
    reg.register(repository_id="escrow", application="escrow", git_url="https://gitlab.local/escrow.git")
    return arts, reg


async def test_batch_lifecycle_guards_linkage_and_status_derivation(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[5]
    arts, reg = _setup(tmp_path)
    tracker = FixtureIssueTrackerProvider(root / "data/fixtures/jira")
    scm = FixtureScmProvider(root / "data/fixtures/gitlab")

    s_jira = create_source(arts, {"kind": "jira_issue", "reference": "ESC-101"})
    await validate_source(arts, s_jira["source_id"], issue_tracker=tracker, scm=scm, registry=reg)

    batch = create_batch(
        arts,
        domain="escrow",
        source_ids=[s_jira["source_id"]],
        pipeline_ids=["past_experience_ingest"],
        params={"include_open": False},
        created_by="alice",
    )
    assert batch["status"] == "draft"
    assert batch["created_by"] == "alice"
    assert batch["active_semantic_version"] is None

    dispatched: list[str] = []

    def _create_run(pipeline_id: str, params: dict[str, Any], *, triggered_by: str = "anonymous") -> str:
        rid = f"run_{pipeline_id}_1"
        arts.put_pipeline_run(
            rid,
            pipeline_id,
            {
                "status": "queued",
                "params": params,
                "triggered_by": triggered_by,
                "started_at": "2026-12-11T00:00:00Z",
                "heartbeat_at": "2026-12-11T00:00:01Z",
                "duration_ms": None,
                "report": None,
                "error": None,
                "log_path": None,
            },
        )
        return rid

    # Refused when unvalidated
    with pytest.raises(BatchValidationError, match="no stored validation report"):
        start_batch(
            arts,
            batch["batch_id"],
            create_run_fn=_create_run,
            dispatch_fn=dispatched.append,
        )

    # Validate -> executable=True
    report = validate_and_store_batch(arts, batch["batch_id"])
    assert report["executable"] is True

    started = start_batch(
        arts,
        batch["batch_id"],
        create_run_fn=_create_run,
        dispatch_fn=dispatched.append,
        triggered_by="alice",
    )
    assert started["status"] == "running"
    assert started["run_ids"] == ["run_past_experience_ingest_1"]
    assert dispatched == ["run_past_experience_ingest_1"]
    assert len(started["runs"]) == 1
    assert started["runs"][0]["status"] == "queued"
    assert started["runs"][0]["heartbeat_at"] == "2026-12-11T00:00:01Z"

    # Non-terminal stays running
    arts.put_pipeline_run(
        "run_past_experience_ingest_1",
        "past_experience_ingest",
        {"status": "running", "params": {}, "heartbeat_at": "2026-12-11T00:00:05Z"},
    )
    mid = get_batch(arts, batch["batch_id"])
    assert mid is not None and mid["status"] == "running"

    # Terminal succeeded updates batch status and finished_at
    arts.put_pipeline_run(
        "run_past_experience_ingest_1",
        "past_experience_ingest",
        {
            "status": "succeeded",
            "params": {},
            "duration_ms": 42.5,
            "report": {"issues": 1},
            "error": None,
        },
    )
    done = get_batch(arts, batch["batch_id"])
    assert done is not None
    assert done["status"] == "succeeded"
    assert done["finished_at"] is not None
    assert done["runs"][0]["duration_ms"] == 42.5
    assert done["runs"][0]["report"] == {"issues": 1}

    listed = list_batches(arts, domain="escrow", status="succeeded")
    assert [b["batch_id"] for b in listed] == [batch["batch_id"]]


async def test_batch_start_refuses_non_executable_validation(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[5]
    arts, reg = _setup(tmp_path)
    tracker = FixtureIssueTrackerProvider(root / "data/fixtures/jira")
    scm = FixtureScmProvider(root / "data/fixtures/gitlab")

    s_jira = create_source(arts, {"kind": "jira_issue", "reference": "ESC-101"})
    await validate_source(arts, s_jira["source_id"], issue_tracker=tracker, scm=scm, registry=reg)

    batch = create_batch(
        arts,
        domain="escrow",
        source_ids=[s_jira["source_id"]],
        pipeline_ids=["code_to_engineering_kg"],
    )
    rep = validate_and_store_batch(arts, batch["batch_id"])
    assert rep["executable"] is False

    with pytest.raises(BatchValidationError, match="gitlab_repo"):
        start_batch(
            arts,
            batch["batch_id"],
            create_run_fn=lambda *_a, **_k: "never",
            dispatch_fn=lambda _r: None,
        )
