"""Tests for /ingest/links Studio routes and /webhooks/gitlab/merge-request (ADR-041)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from apps.agent_api.main import app
from fastapi.testclient import TestClient
from packages.common.providers.issue_tracker import IssueRecord
from packages.common.providers.scm import MergeRequestRecord
from packages.common.providers.testing import (
    FakeGraphStore,
    MockIssueTrackerProvider,
    MockScmProvider,
)
from packages.common.settings import Settings
from pydantic import SecretStr


def _review_key() -> SimpleNamespace:
    return SimpleNamespace(label="alice", scopes=("ontology.review",))


def test_webhook_disabled_when_secret_unset() -> None:
    cfg = Settings()
    assert cfg.scm.webhook_secret.get_secret_value() == ""
    with patch("apps.agent_api.webhook_routes.get_settings", return_value=cfg):
        client = TestClient(app)
        resp = client.post(
            "/webhooks/gitlab/merge-request",
            json={"object_kind": "merge_request"},
        )
    assert resp.status_code == 503
    assert "SCM__WEBHOOK_SECRET" not in resp.text


def test_webhook_auth_length_mismatch_size_cap_and_sticky_return() -> None:
    cfg = Settings()
    cfg.scm.webhook_secret = SecretStr("s3cr3t-token")
    cfg.scm.webhook_max_bytes = 500
    gs = FakeGraphStore()
    tracker = MockIssueTrackerProvider([])
    scm = MockScmProvider([])

    with (
        patch("apps.agent_api.webhook_routes.get_settings", return_value=cfg),
        patch("apps.agent_api.webhook_routes.get_graph_store", return_value=gs),
        patch("apps.agent_api.webhook_routes.get_issue_tracker_provider", return_value=tracker),
        patch("apps.agent_api.webhook_routes.get_scm_provider", return_value=scm),
        patch("apps.agent_api.webhook_routes.get_pii_provider", return_value=None),
        patch("apps.agent_api.ingest_routes.get_settings", return_value=cfg),
        patch("apps.agent_api.ingest_routes.get_graph_store", return_value=gs),
        patch("apps.agent_api.ingest_routes.require_scope", return_value=_review_key()),
    ):
        client = TestClient(app)

        # Wrong-length token -> 401 (never 500)
        bad_len = client.post(
            "/webhooks/gitlab/merge-request",
            headers={"X-Gitlab-Token": "x"},
            json={"object_kind": "merge_request"},
        )
        assert bad_len.status_code == 401

        # Oversized payload -> 413
        big = client.post(
            "/webhooks/gitlab/merge-request",
            headers={"X-Gitlab-Token": "s3cr3t-token"},
            json={"object_kind": "merge_request", "pad": "x" * 600},
        )
        assert big.status_code == 413

        # Valid payload -> 200 candidate link
        payload = {
            "object_kind": "merge_request",
            "project": {"id": 42},
            "object_attributes": {
                "iid": 12,
                "title": "SEF-42: webhook test",
                "description": "",
                "source_branch": "main",
            },
        }
        ok = client.post(
            "/webhooks/gitlab/merge-request",
            headers={"X-Gitlab-Token": "s3cr3t-token"},
            json=payload,
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["discovered"] == 1
        lid = body["links"][0]["link_id"]
        assert body["links"][0]["mr_id"] == "42!12"
        assert body["links"][0]["verification_status"] == "candidate"

        # Human rejects -> subsequent webhook returns sticky 'rejected'
        rej = client.post(
            f"/ingest/links/{lid}/decide",
            headers={"X-API-Key": "test"},
            json={"decision": "reject", "reviewer": "alice"},
        )
        assert rej.status_code == 200

        again = client.post(
            "/webhooks/gitlab/merge-request",
            headers={"X-Gitlab-Token": "s3cr3t-token"},
            json=payload,
        )
        assert again.status_code == 200
        assert again.json()["links"][0]["verification_status"] == "rejected"


def test_ingest_links_auth_validation_and_sticky_decide() -> None:
    cfg = Settings()
    gs = FakeGraphStore()
    issue = IssueRecord(
        key="ESC-55",
        summary="Test issue",
        description="Needs link",
        status="Resolved",
    )
    mr = MergeRequestRecord(
        id="10!55",
        project_id="10",
        iid="55",
        title="ESC-55: fix",
        description="fixes ESC-55",
        state="merged",
        web_url="https://gitlab.local/escrow/merge_requests/55",
    )
    tracker = MockIssueTrackerProvider([issue])
    scm = MockScmProvider([mr])

    client = TestClient(app)

    # Unauthenticated GET /ingest/links -> 401
    unauth = client.get("/ingest/links")
    assert unauth.status_code == 401

    with (
        patch("apps.agent_api.ingest_routes.get_settings", return_value=cfg),
        patch("apps.agent_api.ingest_routes.get_graph_store", return_value=gs),
        patch("apps.agent_api.ingest_routes.get_issue_tracker_provider", return_value=tracker),
        patch("apps.agent_api.ingest_routes.get_scm_provider", return_value=scm),
        patch("apps.agent_api.ingest_routes.get_pii_provider", return_value=None),
        patch("apps.agent_api.ingest_routes.require_scope", return_value=_review_key()),
    ):
        # Invalid status filter -> 422
        bad_status = client.get("/ingest/links?status=bogus", headers={"X-API-Key": "test"})
        assert bad_status.status_code == 422

        # Invalid issue_key format -> 422
        bad_key = client.post(
            "/ingest/links",
            headers={"X-API-Key": "test"},
            json={"issue_key": "../etc/passwd"},
        )
        assert bad_key.status_code == 422

        # Discover
        r1 = client.post(
            "/ingest/links",
            headers={"X-API-Key": "test"},
            json={"issue_key": "ESC-55"},
        )
        assert r1.status_code == 200
        links = r1.json()["links"]
        assert len(links) == 1
        lid = links[0]["link_id"]
        assert links[0]["verification_status"] == "candidate"

        # Confirm
        r2 = client.post(
            f"/ingest/links/{lid}/decide",
            headers={"X-API-Key": "test"},
            json={"decision": "confirm", "reviewer": "alice", "note": "verified"},
        )
        assert r2.status_code == 200
        assert r2.json()["link"]["verification_status"] == "human_confirmed"

        # Rediscover must keep human_confirmed
        r3 = client.post(
            "/ingest/links",
            headers={"X-API-Key": "test"},
            json={"issue_key": "ESC-55"},
        )
        assert r3.status_code == 200
        assert r3.json()["links"][0]["verification_status"] == "human_confirmed"
