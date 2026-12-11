"""Pipeline control plane route tests (ADR-033)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.asyncio
async def test_catalog_start_and_get_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "pipeline_store"
    reg = tmp_path / "repositories.yaml"
    reg.write_text("repositories: []\n", encoding="utf-8")
    monkeypatch.setenv("EAKG_STORE__BACKEND", "file")
    monkeypatch.setenv("EAKG_STORE__FILE_SHARD_DIR", str(root))
    monkeypatch.setenv("EAKG__REGISTRY_PATH", str(reg))
    monkeypatch.setenv("EAKG__WORKSPACE_DIR", str(tmp_path / "workspace"))
    from packages.common.settings import get_settings

    get_settings.cache_clear()

    from packages.pipelines import catalog as catalog_mod
    from packages.pipelines.catalog import PipelineSpec
    from packages.pipelines.runner import execute_run

    async def _ok(_params: dict[str, Any]) -> dict[str, Any]:
        return {"status": "ok", "operations": 1}

    monkeypatch.setitem(
        catalog_mod.PIPELINES,
        "openapi_to_api_index",
        PipelineSpec(
            pipeline_id="openapi_to_api_index",
            title="OpenAPI → ApiIndex",
            description="test",
            entrypoint=_ok,
            default_params={"environment": "dev"},
        ),
    )
    monkeypatch.setattr(
        "apps.agent_api.pipeline_routes.dispatch_local",
        lambda _run_id: None,
    )

    from apps.agent_api.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        cat = await client.get("/pipelines/catalog")
        assert cat.status_code == 200
        assert any(
            p["pipeline_id"] == "openapi_to_api_index" for p in cat.json()["pipelines"]
        )

        # Default RegisterKeyRequest includes pipelines.run
        reg = await client.post("/ontology/keys", json={"label": "studio-runner"})
        assert reg.status_code == 200
        assert "pipelines.run" in reg.json()["scopes"]
        headers = {"X-API-Key": reg.json()["api_key"]}

        missing = await client.post(
            "/pipelines/no_such/runs",
            headers=headers,
            json={"environment": "dev"},
        )
        assert missing.status_code == 404

        started = await client.post(
            "/pipelines/openapi_to_api_index/runs",
            headers=headers,
            json={"environment": "dev", "triggered_by": "tester"},
        )
        assert started.status_code == 202
        run_id = started.json()["run_id"]

        await execute_run(run_id)

        got = await client.get(f"/pipelines/runs/{run_id}")
        assert got.status_code == 200
        body = got.json()
        assert body["status"] == "succeeded"
        assert body["report"]["operations"] == 1
        assert "logs" in body

        listed = await client.get("/pipelines/runs?pipeline_id=openapi_to_api_index")
        assert listed.status_code == 200
        assert any(r["run_id"] == run_id for r in listed.json()["runs"])


@pytest.mark.asyncio
async def test_start_run_merges_params_body_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``StartRunBody.params`` free-form overrides land in the run's stored params."""
    root = tmp_path / "pipeline_store"
    reg = tmp_path / "repositories.yaml"
    reg.write_text("repositories: []\n", encoding="utf-8")
    monkeypatch.setenv("EAKG_STORE__BACKEND", "file")
    monkeypatch.setenv("EAKG_STORE__FILE_SHARD_DIR", str(root))
    monkeypatch.setenv("EAKG__REGISTRY_PATH", str(reg))
    monkeypatch.setenv("EAKG__WORKSPACE_DIR", str(tmp_path / "workspace"))
    from packages.common.settings import get_settings

    get_settings.cache_clear()

    from packages.pipelines import catalog as catalog_mod
    from packages.pipelines.catalog import PipelineSpec
    from packages.pipelines.runner import get_run

    async def _echo(_params: dict[str, Any]) -> dict[str, Any]:
        return {"status": "ok"}

    monkeypatch.setitem(
        catalog_mod.PIPELINES,
        "fake_params_echo",
        PipelineSpec(
            pipeline_id="fake_params_echo",
            title="Fake Params Echo",
            description="test",
            entrypoint=_echo,
        ),
    )
    monkeypatch.setattr(
        "apps.agent_api.pipeline_routes.dispatch_local",
        lambda _run_id: None,
    )

    from apps.agent_api.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        reg = await client.post("/ontology/keys", json={"label": "studio-params"})
        assert reg.status_code == 200
        started = await client.post(
            "/pipelines/fake_params_echo/runs",
            headers={"X-API-Key": reg.json()["api_key"]},
            json={
                "environment": "dev",
                "params": {"dry_run": True, "space_keys": ["SC"]},
            },
        )
        assert started.status_code == 202
        run_id = started.json()["run_id"]

    row = get_run(run_id)
    assert row is not None
    assert row["params"]["dry_run"] is True
    assert row["params"]["space_keys"] == ["SC"]
    assert row["params"]["environment"] == "dev"
    assert row["triggered_by"] == "studio-params"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("key_mode", "expected_status", "expected_detail_sub"),
    [
        ("none", 401, "X-API-Key required"),
        ("invalid", 401, "Invalid API key"),
        ("wrong_scope", 403, "pipelines.run"),
        ("scoped", 202, None),
    ],
)
async def test_start_run_auth_table(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    key_mode: str,
    expected_status: int,
    expected_detail_sub: str | None,
) -> None:
    root = tmp_path / "pipeline_store"
    reg_path = tmp_path / "repositories.yaml"
    reg_path.write_text("repositories: []\n", encoding="utf-8")
    monkeypatch.setenv("EAKG_STORE__BACKEND", "file")
    monkeypatch.setenv("EAKG_STORE__FILE_SHARD_DIR", str(root))
    monkeypatch.setenv("EAKG__REGISTRY_PATH", str(reg_path))
    monkeypatch.setenv("EAKG__WORKSPACE_DIR", str(tmp_path / "workspace"))
    from packages.common.settings import get_settings

    get_settings.cache_clear()

    from packages.pipelines import catalog as catalog_mod
    from packages.pipelines.catalog import PipelineSpec
    from packages.pipelines.runner import get_run

    async def _ok(_params: dict[str, Any]) -> dict[str, Any]:
        return {"status": "ok"}

    monkeypatch.setitem(
        catalog_mod.PIPELINES,
        "auth_check_pipeline",
        PipelineSpec(
            pipeline_id="auth_check_pipeline",
            title="Auth check",
            description="test",
            entrypoint=_ok,
        ),
    )
    monkeypatch.setattr(
        "apps.agent_api.pipeline_routes.dispatch_local",
        lambda _run_id: None,
    )

    from apps.agent_api.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Read routes stay open without any API key
        assert (await client.get("/pipelines/catalog")).status_code == 200
        assert (await client.get("/pipelines/runs")).status_code == 200

        headers: dict[str, str] = {}
        if key_mode == "invalid":
            headers["X-API-Key"] = "bad-key-value"
        elif key_mode == "wrong_scope":
            r = await client.post(
                "/ontology/keys",
                json={"label": "review-only", "scopes": ["ontology.review"]},
            )
            headers["X-API-Key"] = r.json()["api_key"]
        elif key_mode == "scoped":
            r = await client.post(
                "/ontology/keys",
                json={"label": "ops-runner", "scopes": ["pipelines.run"]},
            )
            headers["X-API-Key"] = r.json()["api_key"]

        resp = await client.post(
            "/pipelines/auth_check_pipeline/runs",
            headers=headers,
            json={"environment": "dev"},
        )
        assert resp.status_code == expected_status
        if expected_detail_sub is not None:
            assert expected_detail_sub in resp.json()["detail"]
        else:
            run_id = resp.json()["run_id"]
            row = get_run(run_id)
            assert row is not None
            assert row["triggered_by"] == "ops-runner"
            detail = await client.get(f"/pipelines/runs/{run_id}")
            assert detail.status_code == 200
