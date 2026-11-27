"""ADR-035 Phase 2 — /ontology/* route auth + scope tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.asyncio
async def test_ontology_routes_scope_enforcement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from packages.eakg.artifact_store import FileEakgArtifactStore

    store = FileEakgArtifactStore(tmp_path / "store", registry_path=tmp_path / "r.yaml")
    store.ensure_schema()

    # Pin review's store to the isolated tmp store.
    monkeypatch.setattr(
        "packages.eakg.ontology_review.get_eakg_artifact_store", lambda *a, **k: store
    )

    # Seed one pending candidate for a known domain.
    from packages.eakg.ontology_review import register_domain
    from packages.eakg.ontology_state import ontology_repository_id, signature

    register_domain(store, "escrow")
    sig = signature("escrow", "concept", "Escrow Analysis")
    store.append_proposal(
        ontology_repository_id("escrow"),
        {
            "candidate_id": sig,
            "domain": "escrow",
            "kind": "concept",
            "label": "Escrow Analysis",
            "signature": sig,
            "evidence": [{"page_id": "p1", "quote": "q", "quote_hash": "h"}],
        },
    )

    from apps.agent_api.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Read routes are open.
        domains = await client.get("/ontology/domains")
        assert domains.status_code == 200
        assert "escrow" in domains.json()["domains"]

        cands = await client.get("/ontology/candidates", params={"domain": "escrow"})
        assert cands.status_code == 200
        assert len(cands.json()["candidates"]) == 1

        # Decide without a key -> 401.
        no_key = await client.post(
            f"/ontology/candidates/{sig}/decide",
            json={"action": "approve", "expected_revision": 0},
        )
        assert no_key.status_code == 401

        # Register a review-only key.
        reg = await client.post("/ontology/keys", json={"scopes": ["ontology.review"]})
        assert reg.status_code == 200
        review_key = reg.json()["api_key"]

        # Review scope can decide.
        ok = await client.post(
            f"/ontology/candidates/{sig}/decide",
            headers={"X-API-Key": review_key},
            json={"action": "approve", "expected_revision": 0, "reviewer": "t"},
        )
        assert ok.status_code == 200
        assert ok.json()["candidate"]["status"] == "approved"

        # Stale revision -> 409.
        conflict = await client.post(
            f"/ontology/candidates/{sig}/decide",
            headers={"X-API-Key": review_key},
            json={"action": "reject", "expected_revision": 0},
        )
        assert conflict.status_code == 409

        # Review scope must NOT be able to publish (needs ontology.publish).
        forbidden = await client.post(
            "/ontology/domains/escrow/publish",
            headers={"X-API-Key": review_key},
            json={"reviewer": "t"},
        )
        assert forbidden.status_code == 403

        # Publish with a publish-scoped key succeeds.
        reg2 = await client.post("/ontology/keys", json={"scopes": ["ontology.publish"]})
        publish_key = reg2.json()["api_key"]
        published = await client.post(
            "/ontology/domains/escrow/publish",
            headers={"X-API-Key": publish_key},
            json={"reviewer": "t"},
        )
        assert published.status_code == 200
        assert published.json()["status"] == "ok"
        assert published.json()["version"] == "0.1.0"

        monkeypatch.setattr(
            "packages.eakg.semantic.release.get_eakg_artifact_store",
            lambda *a, **k: store,
        )

        releases = await client.get("/ontology/domains/escrow/releases")
        assert releases.status_code == 200
        body = releases.json()
        assert body["active"] == "0.1.0"
        assert any(r["version"] == "0.1.0" for r in body["releases"])

        art = await client.get(
            "/ontology/domains/escrow/artifact",
            params={"version": "0.1.0", "format": "turtle"},
        )
        assert art.status_code == 200
        assert "skos" in art.json()["body"].lower() or "@prefix" in art.json()["body"]

        draft = await client.get(
            "/ontology/domains/escrow/artifact",
            params={"format": "turtle"},
        )
        assert draft.status_code == 200
        assert draft.json()["version"] is None

        bad = await client.get(
            "/ontology/domains/escrow/artifact",
            params={"format": "xml"},
        )
        assert bad.status_code == 400
