"""FastAPI route, authorization, preservation, and E2E fixture tests for /ingest/*."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from packages.common.providers.issue_tracker import FixtureIssueTrackerProvider
from packages.common.providers.scm import FixtureScmProvider
from packages.common.providers.testing import FakeGraphStore
from packages.common.settings import get_settings
from packages.eakg.models import RepoInterface
from packages.eakg.runtime import eakg_runtime
from packages.pipelines.runner import execute_run


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _configure_file_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = Path(__file__).resolve().parents[5]
    shard_dir = tmp_path / "pipeline_store"
    reg_path = tmp_path / "repositories.yaml"
    reg_path.write_text("repositories: []\n", encoding="utf-8")

    monkeypatch.setenv("EAKG_STORE__BACKEND", "file")
    monkeypatch.setenv("EAKG_STORE__FILE_SHARD_DIR", str(shard_dir))
    monkeypatch.setenv("EAKG__REGISTRY_PATH", str(reg_path))
    monkeypatch.setenv("EAKG__WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("EAKG__TAAC_FIXTURE_PATH", str(root / "data/eakg/fixtures/taac-client-config.redacted.json"))
    monkeypatch.setenv("ISSUE_TRACKER__BACKEND", "fixtures")
    monkeypatch.setenv("ISSUE_TRACKER__FIXTURES_DIR", str(root / "data/fixtures/jira"))
    monkeypatch.setenv("SCM__BACKEND", "fixtures")
    monkeypatch.setenv("SCM__FIXTURES_DIR", str(root / "data/fixtures/gitlab"))
    get_settings.cache_clear()
    return shard_dir


@pytest.mark.asyncio
async def test_ingest_route_scopes_validation_guards_and_publishers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_file_env(tmp_path, monkeypatch)
    gs = FakeGraphStore()
    monkeypatch.setattr("apps.agent_api.ingest_routes.get_graph_store", lambda: gs)
    monkeypatch.setattr("packages.pipelines.catalog.get_graph_store", lambda: gs)
    monkeypatch.setattr("apps.agent_api.ingest_routes.dispatch_local", lambda _run_id: None)

    from apps.agent_api.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Mint keys with distinct scopes
        k_review = (
            await client.post(
                "/ontology/keys",
                json={"label": "rev-user", "scopes": ["ontology.review"]},
            )
        ).json()["api_key"]
        k_run = (
            await client.post(
                "/ontology/keys",
                json={"label": "run-user", "scopes": ["pipelines.run"]},
            )
        ).json()["api_key"]
        k_pub = (
            await client.post(
                "/ontology/keys",
                json={"label": "pub-user", "scopes": ["ontology.publish"]},
            )
        ).json()["api_key"]

        # Read routes open
        assert (await client.get("/ingest/sources")).status_code == 200
        cat = await client.get("/ingest/pipelines")
        assert cat.status_code == 200
        by_id = {p["pipeline_id"]: p for p in cat.json()["pipelines"]}
        assert "jira_issue" in by_id["past_experience_ingest"]["supported_source_kinds"]
        assert "gitlab_repo" in by_id["code_to_engineering_kg"]["supported_source_kinds"]
        assert "doc_url" in by_id["process_extraction"]["supported_source_kinds"]
        assert (await client.get("/ingest/repositories")).status_code == 200

        # 401 / 403 checks for source create & delete
        assert (
            await client.post(
                "/ingest/sources", json={"kind": "jira_issue", "reference": "ESC-101"}
            )
        ).status_code == 401
        assert (
            await client.post(
                "/ingest/sources",
                headers={"X-API-Key": k_run},
                json={"kind": "jira_issue", "reference": "ESC-101"},
            )
        ).status_code == 403

        # 422 on extra PII fields
        assert (
            await client.post(
                "/ingest/sources",
                headers={"X-API-Key": k_review},
                json={"kind": "jira_issue", "reference": "ESC-101", "notes": "SSN 123-45-6789"},
            )
        ).status_code == 422

        # Create + validate Jira source
        s_resp = await client.post(
            "/ingest/sources",
            headers={"X-API-Key": k_review},
            json={"kind": "jira_issue", "reference": "ESC-101"},
        )
        assert s_resp.status_code == 201
        sid = s_resp.json()["source"]["source_id"]
        assert s_resp.json()["source"]["created_by"] == "rev-user"

        v_resp = await client.post(f"/ingest/sources/{sid}/validate")
        assert v_resp.status_code == 200
        assert v_resp.json()["source"]["validation"]["ok"] is True

        # Register repository scope checks
        assert (
            await client.post(
                "/ingest/repositories",
                json={"repository_id": "fees", "application": "fees"},
            )
        ).status_code == 401
        assert (
            await client.post(
                "/ingest/repositories",
                headers={"X-API-Key": k_pub},
                json={"repository_id": "fees", "application": "fees"},
            )
        ).status_code == 403
        reg_resp = await client.post(
            "/ingest/repositories",
            headers={"X-API-Key": k_review},
            json={"repository_id": "fees", "application": "fees", "git_url": "https://gitlab.local/fees.git"},
        )
        assert reg_resp.status_code == 201

        # Create batch scope checks
        assert (
            await client.post(
                "/ingest/batches",
                json={"domain": "escrow", "source_ids": [sid], "pipeline_ids": ["past_experience_ingest"]},
            )
        ).status_code == 401
        b_resp = await client.post(
            "/ingest/batches",
            headers={"X-API-Key": k_review},
            json={"domain": "escrow", "source_ids": [sid], "pipeline_ids": ["past_experience_ingest"]},
        )
        assert b_resp.status_code == 201
        bid = b_resp.json()["batch"]["batch_id"]

        # Start runs refused without key (401), wrong scope (403), or unvalidated batch (409)
        assert (await client.post(f"/ingest/batches/{bid}/runs")).status_code == 401
        assert (
            await client.post(
                f"/ingest/batches/{bid}/runs",
                headers={"X-API-Key": k_review},
            )
        ).status_code == 403
        unval = await client.post(
            f"/ingest/batches/{bid}/runs",
            headers={"X-API-Key": k_run},
        )
        assert unval.status_code == 409

        # Validate batch -> executable=True, then start -> 202
        bval = await client.post(f"/ingest/batches/{bid}/validate")
        assert bval.status_code == 200
        assert bval.json()["executable"] is True

        started = await client.post(
            f"/ingest/batches/{bid}/runs",
            headers={"X-API-Key": k_run},
        )
        assert started.status_code == 202
        run_ids = started.json()["run_ids"]
        assert len(run_ids) == 1

        # Publish / process approve wrappers require ontology.publish and invoke underlying publishers
        proc_calls: list[tuple[str, str, str]] = []
        cat_calls: list[str] = []

        async def _fake_set_review(store_arg: Any, pid: str, status: str, *, reviewer: str = "", **_k: Any) -> dict[str, Any]:
            proc_calls.append((pid, status, reviewer))
            return {"process_id": pid, "hasReviewStatus": status, "reviewer": reviewer}

        def _fake_publish_catalog(_store_arg: Any, **_k: Any) -> int:
            cat_calls.append("published")
            return 12

        monkeypatch.setattr("apps.agent_api.ingest_routes.process_graph.set_review_status", _fake_set_review)
        monkeypatch.setattr("apps.agent_api.ingest_routes.eakg_review.publish_approved_catalog", _fake_publish_catalog)

        assert (await client.post("/ingest/processes/efta_sensitive/approve")).status_code == 401
        assert (
            await client.post(
                "/ingest/processes/efta_sensitive/approve",
                headers={"X-API-Key": k_review},
            )
        ).status_code == 403
        p_ok = await client.post(
            "/ingest/processes/efta_sensitive/approve",
            headers={"X-API-Key": k_pub},
            json={"reviewer": "anonymous"},
        )
        assert p_ok.status_code == 200
        assert proc_calls == [("efta_sensitive", "approved", "pub-user")]

        assert (await client.post("/ingest/publish/eakg-catalog")).status_code == 401
        assert (
            await client.post(
                "/ingest/publish/eakg-catalog",
                headers={"X-API-Key": k_review},
            )
        ).status_code == 403
        c_ok = await client.post(
            "/ingest/publish/eakg-catalog",
            headers={"X-API-Key": k_pub},
        )
        assert c_ok.status_code == 200
        assert c_ok.json()["triples"] == 12
        assert cat_calls == ["published"]

        # Delete source scope check
        assert (await client.delete(f"/ingest/sources/{sid}")).status_code == 401
        assert (
            await client.delete(f"/ingest/sources/{sid}", headers={"X-API-Key": k_run})
        ).status_code == 403
        assert (
            await client.delete(f"/ingest/sources/{sid}", headers={"X-API-Key": k_review})
        ).status_code == 200


@pytest.mark.asyncio
async def test_preservation_and_no_cascade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_file_env(tmp_path, monkeypatch)
    gs = FakeGraphStore()
    monkeypatch.setattr("apps.agent_api.ingest_routes.get_graph_store", lambda: gs)

    from apps.agent_api.main import app

    paths = {getattr(r, "path", "") for r in app.routes}
    # No new semantic candidate decide or semantic domain publish routes under /ingest
    assert not any(p.startswith("/ingest/") and "candidate" in p for p in paths)
    assert not any(p.startswith("/ingest/") and "semantic" in p and "publish" in p for p in paths)
    # Existing routes preserved
    assert "/pipelines/catalog" in paths
    assert "/ontology/domains" in paths
    assert "/ontology/candidates/{candidate_id}/decide" in paths
    assert "/ontology/domains/{domain}/publish" in paths

    # Publishing EAKG catalog never touches semantic releases or process graphs
    sem_publish_called = False
    monkeypatch.setattr(
        "packages.eakg.semantic.release.publish",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("semantic release cascaded")),
    )
    _reg, _store, arts = eakg_runtime(get_settings())
    arts.ensure_schema()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        k_pub = (
            await client.post("/ontology/keys", json={"scopes": ["ontology.publish"]})
        ).json()["api_key"]
        res = await client.post("/ingest/publish/eakg-catalog", headers={"X-API-Key": k_pub})
        assert res.status_code == 200
        assert not sem_publish_called
        assert (await client.get("/pipelines/catalog")).status_code == 200
        assert (await client.get("/ontology/domains")).status_code == 200


@pytest.mark.asyncio
async def test_ingest_end_to_end_integration_batch_to_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path(__file__).resolve().parents[5]
    _configure_file_env(tmp_path, monkeypatch)
    gs = FakeGraphStore()
    monkeypatch.setattr("apps.agent_api.ingest_routes.get_graph_store", lambda: gs)
    monkeypatch.setattr("packages.pipelines.catalog.get_graph_store", lambda: gs)
    monkeypatch.setattr(
        "packages.pipelines.catalog.get_issue_tracker_provider",
        lambda: FixtureIssueTrackerProvider(root / "data/fixtures/jira"),
    )
    monkeypatch.setattr(
        "packages.pipelines.catalog.get_scm_provider",
        lambda: FixtureScmProvider(root / "data/fixtures/gitlab"),
    )
    monkeypatch.setattr(
        "packages.eakg.ingest.sources.get_issue_tracker_provider",
        lambda: FixtureIssueTrackerProvider(root / "data/fixtures/jira"),
    )
    monkeypatch.setattr(
        "packages.eakg.ingest.sources.get_scm_provider",
        lambda: FixtureScmProvider(root / "data/fixtures/gitlab"),
    )
    monkeypatch.setattr("apps.agent_api.ingest_routes.dispatch_local", lambda _run_id: None)

    # Seed registered repo with extracted interface
    reg, store, arts = eakg_runtime(get_settings())
    arts.ensure_schema()
    reg.register(repository_id="fees", application="fees", git_url="https://gitlab.local/fees.git")
    store.write_interface(
        RepoInterface(
            repository_id="fees",
            application_id="fees",
            commit_sha="c1",
            operations=[
                {"method": "GET", "path": "/api/fees", "action": "ListFees", "key": "fees|GET|/api/fees"},
                {"method": "POST", "path": "/api/fees", "action": "ApplyFee", "key": "fees|POST|/api/fees"},
            ],
        )
    )

    from apps.agent_api.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        key = (await client.post("/ontology/keys", json={"label": "e2e-studio"})).json()["api_key"]
        headers = {"X-API-Key": key}

        # Batch 1: Jira ticket -> past_experience_ingest
        s_jira = (
            await client.post(
                "/ingest/sources",
                headers=headers,
                json={"kind": "jira_issue", "reference": "ESC-101"},
            )
        ).json()["source"]
        await client.post(f"/ingest/sources/{s_jira['source_id']}/validate")

        b1 = (
            await client.post(
                "/ingest/batches",
                headers=headers,
                json={
                    "domain": "escrow",
                    "source_ids": [s_jira["source_id"]],
                    "pipeline_ids": ["past_experience_ingest"],
                },
            )
        ).json()["batch"]
        v1 = (await client.post(f"/ingest/batches/{b1['batch_id']}/validate")).json()
        assert v1["executable"] is True
        started1 = (
            await client.post(f"/ingest/batches/{b1['batch_id']}/runs", headers=headers)
        ).json()
        for rid in started1["run_ids"]:
            await execute_run(rid)

        b1_detail = (await client.get(f"/ingest/batches/{b1['batch_id']}")).json()["batch"]
        assert b1_detail["status"] == "succeeded"
        assert b1_detail["runs"][0]["status"] == "succeeded"

        rev1 = (await client.get(f"/ingest/batches/{b1['batch_id']}/review")).json()["items"]
        assert any(it["family"] == "past_experience" and it["source_span"] for it in rev1)

        # Batch 2: Repo -> capability_proposals, reject 1, approve 1, check diff & filters
        s_repo = (
            await client.post(
                "/ingest/sources",
                headers=headers,
                json={"kind": "gitlab_repo", "reference": "fees"},
            )
        ).json()["source"]
        await client.post(f"/ingest/sources/{s_repo['source_id']}/validate")
        b2 = (
            await client.post(
                "/ingest/batches",
                headers=headers,
                json={
                    "domain": "fees",
                    "source_ids": [s_repo["source_id"]],
                    "pipeline_ids": ["capability_proposals"],
                },
            )
        ).json()["batch"]
        assert (await client.post(f"/ingest/batches/{b2['batch_id']}/validate")).json()["executable"] is True
        started2 = (
            await client.post(f"/ingest/batches/{b2['batch_id']}/runs", headers=headers)
        ).json()
        for rid in started2["run_ids"]:
            await execute_run(rid)

        rev2 = (
            await client.get(f"/ingest/batches/{b2['batch_id']}/review?family=capability")
        ).json()["items"]
        assert len(rev2) == 2

        # Decide one rejected and one approved (requires ontology.review)
        assert (
            await client.post(
                f"/ingest/proposals/{rev2[0]['item_id']}/decide",
                json={"decision": "rejected"},
            )
        ).status_code == 401
        d_rej = await client.post(
            f"/ingest/proposals/{rev2[0]['item_id']}/decide",
            headers=headers,
            json={"decision": "rejected"},
        )
        assert d_rej.status_code == 200
        d_app = await client.post(
            f"/ingest/proposals/{rev2[1]['item_id']}/decide",
            headers=headers,
            json={"decision": "approved"},
        )
        assert d_app.status_code == 200

        diff2 = (await client.get(f"/ingest/batches/{b2['batch_id']}/diff")).json()
        assert diff2["totals"]["rejected"] == 1
        assert diff2["totals"]["new"] == 1
        assert diff2["by_family"]["capability"]["entities"] == 2

        # Filter /ingest/batches by domain & status
        filtered = (await client.get("/ingest/batches?domain=fees&status=succeeded")).json()["batches"]
        assert [b["batch_id"] for b in filtered] == [b2["batch_id"]]
