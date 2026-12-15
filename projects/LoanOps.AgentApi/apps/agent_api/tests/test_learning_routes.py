"""Tests for FastAPI /learnings/* routes, scopes, confirmation gate, and governance."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.agent_api.api_keys_store import get_api_key_store
from apps.agent_api.main import app
from packages.common.providers.factory import get_graph_store
from packages.common.providers.testing import FakeGraphStore
from packages.eakg.artifact_store import FileEakgArtifactStore


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    fake_graph = FakeGraphStore()
    arts = FileEakgArtifactStore(tmp_path / "arts", registry_path=tmp_path / "registry.json")
    monkeypatch.setattr("apps.agent_api.learning_routes.get_graph_store", lambda: fake_graph)
    monkeypatch.setattr(
        "apps.agent_api.learning_routes.eakg_runtime",
        lambda _settings: (None, None, arts),
    )
    _ = get_graph_store
    return TestClient(app)


def test_learnings_routes_auth_confirm_and_governance(client: TestClient) -> None:
    store = get_api_key_store()
    dev_key, _ = store.register("dev-alice", ["ontology.review"])
    steward_key, _ = store.register("steward-bob", ["ontology.review", "ontology.publish"])
    bad_scope_key, _ = store.register("reader-only", ["sse.read"])

    base_payload = {
        "kind": "decision",
        "title": "Isolate learnings in namedGraph/learnings",
        "problem": "ingest_past_experience uses replace_named_graph",
        "solution": "Store learnings in a separate named graph",
        "developer_confirmed": False,
        "context": {
            "repository_id": "LoanOps-Agent",
            "submitted_by": "dev-alice",
            "references": [{"kind": "merge_request", "key": "!77", "url": "https://git/mr/77"}],
        },
        "evidence": [{"kind": "git_commit", "ref": "abc1234", "commit_sha": "abc1234"}],
    }

    # 401 without key
    assert client.post("/learnings/submissions", json=base_payload).status_code == 401
    # 403 with wrong scope
    assert (
        client.post(
            "/learnings/submissions",
            json=base_payload,
            headers={"X-API-Key": bad_scope_key},
        ).status_code
        == 403
    )
    # 422 when developer_confirmed=False
    assert (
        client.post(
            "/learnings/submissions",
            json=base_payload,
            headers={"X-API-Key": dev_key},
        ).status_code
        == 422
    )

    # Extract preview works without writing
    ext = client.post(
        "/learnings/extract",
        json=base_payload,
        headers={"X-API-Key": dev_key},
    )
    assert ext.status_code == 200
    assert ext.json()["evidence_status"] == "verified"
    assert client.get("/learnings").json() == []

    # Submit confirmed learning -> 201
    confirmed = {**base_payload, "developer_confirmed": True}
    created = client.post(
        "/learnings/submissions",
        json=confirmed,
        headers={"X-API-Key": dev_key, "Idempotency-Key": "idem-1"},
    )
    assert created.status_code == 201
    lid = created.json()["learning_id"]

    # Replay -> 200 deduplicated
    replay = client.post(
        "/learnings/submissions",
        json=confirmed,
        headers={"X-API-Key": dev_key, "Idempotency-Key": "idem-1"},
    )
    assert replay.status_code == 200
    assert replay.json()["deduplicated"] is True
    assert replay.json()["learning_id"] == lid

    # AI / denylist reviewer blocked -> 403
    ai_decide = client.post(
        f"/learnings/{lid}/decide",
        json={"decision": "approved", "reviewer": "ai"},
        headers={"X-API-Key": steward_key},
    )
    assert ai_decide.status_code == 403

    # Self-approval blocked -> 403
    self_decide = client.post(
        f"/learnings/{lid}/decide",
        json={"decision": "approved", "reviewer": "dev-alice"},
        headers={"X-API-Key": dev_key},
    )
    assert self_decide.status_code == 403

    # Distinct human steward approves -> 200
    ok_decide = client.post(
        f"/learnings/{lid}/decide",
        json={"decision": "approved", "reviewer": "steward-bob", "note": "Verified MR !77"},
        headers={"X-API-Key": steward_key},
    )
    assert ok_decide.status_code == 200
    assert ok_decide.json()["review_state"] == "approved"
    assert ok_decide.json()["reviewed_by"] == "steward-bob"

    fetched = client.get(f"/learnings/{lid}")
    assert fetched.status_code == 200
    assert fetched.json()["review_state"] == "approved"
