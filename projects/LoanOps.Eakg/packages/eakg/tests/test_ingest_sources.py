"""Tests for source registry CRUD, PII-safe payload rejection, and provider validation."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.common.providers.issue_tracker import FixtureIssueTrackerProvider
from packages.common.providers.scm import FixtureScmProvider
from packages.common.settings import DataConfig, ConfluenceConfig, EakgConfig, Settings
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ingest.sources import (
    create_source,
    delete_source,
    get_source,
    list_sources,
    validate_source,
)
from packages.eakg.registry import RepositoryRegistry
from pydantic import ValidationError


def _make_store(tmp_path: Path) -> tuple[FileEakgArtifactStore, RepositoryRegistry]:
    reg_path = tmp_path / "repositories.yaml"
    arts = FileEakgArtifactStore(tmp_path / "store", registry_path=reg_path)
    arts.ensure_schema()
    reg = RepositoryRegistry(reg_path, artifact_store=arts)
    reg.register(
        repository_id="escrow",
        application="escrow",
        git_url="https://gitlab.local/escrow/escrow-api.git",
    )
    return arts, reg


def test_source_crud_and_pii_safe_shape(tmp_path: Path) -> None:
    arts, _reg = _make_store(tmp_path)

    # Extra fields (notes, email, attachment, etc.) must be rejected
    with pytest.raises(ValidationError):
        create_source(
            arts,
            {"kind": "jira_issue", "reference": "ESC-101", "notes": "John Doe SSN 123-45-6789"},
        )

    # Malformed kind or reference must be rejected before persistence
    with pytest.raises(ValidationError):
        create_source(arts, {"kind": "unknown_kind", "reference": "ESC-101"})
    with pytest.raises(ValidationError):
        create_source(arts, {"kind": "jira_issue", "reference": "not a ticket"})
    with pytest.raises(ValidationError):
        create_source(arts, {"kind": "doc_url", "reference": "relative/path"})

    assert list_sources(arts) == []

    rec = create_source(
        arts,
        {"kind": "jira_issue", "reference": "ESC-101"},
        created_by="studio-user",
    )
    sid = rec["source_id"]
    assert rec["kind"] == "jira_issue"
    assert rec["reference"] == "ESC-101"
    assert rec["created_by"] == "studio-user"
    assert rec["validation"] is None

    listed = list_sources(arts)
    assert len(listed) == 1
    assert listed[0]["source_id"] == sid

    assert delete_source(arts, sid) is True
    assert get_source(arts, sid) is None
    assert list_sources(arts) == []
    assert delete_source(arts, sid) is False


@pytest.mark.asyncio
async def test_validate_source_all_kinds_ok_and_blocking(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[5]
    arts, reg = _make_store(tmp_path)
    tracker = FixtureIssueTrackerProvider(root / "data/fixtures/jira")
    scm = FixtureScmProvider(root / "data/fixtures/gitlab")

    arts.put_kv(
        "docs.crawl_manifest",
        {
            "crawl_hash": "h1",
            "pages": {
                "1887338919": {
                    "path": "SC/account_maintenance.md",
                    "space_key": "SC",
                    "title": "Account Maintenance",
                    "source_url": "https://pennymac.atlassian.net/wiki/spaces/SC/pages/1887338919/Account+Maintenance",
                }
            },
        },
    )
    cfg = Settings(
        eakg=EakgConfig(registry_path=str(tmp_path / "repositories.yaml")),
        data=DataConfig(confluence=ConfluenceConfig(artifact_dir=str(tmp_path / "empty_cache"))),
    )

    # OK cases for all 4 kinds
    s_jira_ok = create_source(arts, {"kind": "jira_issue", "reference": "ESC-101"})
    s_mr_ok = create_source(arts, {"kind": "gitlab_mr", "reference": "MR-401"})
    s_repo_ok = create_source(arts, {"kind": "gitlab_repo", "reference": "escrow"})
    s_doc_ok = create_source(
        arts,
        {
            "kind": "doc_url",
            "reference": "https://pennymac.atlassian.net/wiki/spaces/SC/pages/1887338919/Account+Maintenance",
        },
    )

    v_jira_ok = await validate_source(
        arts, s_jira_ok["source_id"], issue_tracker=tracker, scm=scm, registry=reg, settings=cfg
    )
    v_mr_ok = await validate_source(
        arts, s_mr_ok["source_id"], issue_tracker=tracker, scm=scm, registry=reg, settings=cfg
    )
    v_repo_ok = await validate_source(
        arts, s_repo_ok["source_id"], issue_tracker=tracker, scm=scm, registry=reg, settings=cfg
    )
    v_doc_ok = await validate_source(
        arts, s_doc_ok["source_id"], issue_tracker=tracker, scm=scm, registry=reg, settings=cfg
    )

    for v in (v_jira_ok, v_mr_ok, v_repo_ok, v_doc_ok):
        assert v["validation"]["ok"] is True
        assert v["validation"]["problem"] is None
        assert v["validation"]["validated_at"]

    assert v_jira_ok["resolved_target"] == "ESC-101"
    assert v_mr_ok["resolved_target"] == "MR-401"
    assert v_repo_ok["resolved_target"] == "escrow"
    assert v_doc_ok["resolved_target"] == "1887338919"

    # Blocking cases for all 4 kinds (problem names kind and reference)
    s_jira_bad = create_source(arts, {"kind": "jira_issue", "reference": "ESC-999"})
    s_mr_bad = create_source(arts, {"kind": "gitlab_mr", "reference": "MR-999"})
    s_repo_bad = create_source(arts, {"kind": "gitlab_repo", "reference": "unknown-repo"})
    s_doc_bad = create_source(
        arts,
        {"kind": "doc_url", "reference": "https://pennymac.atlassian.net/wiki/spaces/SC/pages/999999"},
    )

    for src, expected_kind, expected_ref in (
        (s_jira_bad, "jira_issue", "ESC-999"),
        (s_mr_bad, "gitlab_mr", "MR-999"),
        (s_repo_bad, "gitlab_repo", "unknown-repo"),
        (s_doc_bad, "doc_url", "999999"),
    ):
        res = await validate_source(
            arts, src["source_id"], issue_tracker=tracker, scm=scm, registry=reg, settings=cfg
        )
        assert res["validation"]["ok"] is False
        assert expected_kind in res["validation"]["problem"]
        assert expected_ref in res["validation"]["problem"]
        assert res["validation"]["validated_at"]

    with pytest.raises(KeyError):
        await validate_source(arts, "src_missing")
