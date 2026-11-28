"""Integration tests for /vocab/* FastAPI routes."""

from __future__ import annotations

from pathlib import Path

from apps.agent_api.main import app
from fastapi.testclient import TestClient


def test_vocab_api_lifecycle(tmp_path: Path, monkeypatch: object) -> None:
    client = TestClient(app)

    r_ext = client.get("/vocab/extractors")
    assert r_ext.status_code == 200
    exts = r_ext.json()["extractors"]
    ids = {e["extractor_id"] for e in exts}
    assert {"regex_rules", "spacy_np", "cvalue", "yake_ext", "rake_ext", "textrank_ext"} <= ids

    r_src = client.get("/vocab/sources")
    assert r_src.status_code == 200
    assert "supported_source_types" in r_src.json()

    payload = {
        "selected_extractors": ["regex_rules", "rake_ext"],
        "common_config": {
            "domain": "escrow",
            "source_types": ["inline_text"],
            "save_extraction_run": False,
        },
        "inline_texts": [
            {
                "doc_id": "api-doc-1",
                "title": "Escrow Policy",
                "text": "# Escrow Shortage\nEscrow Shortage: Projected balance below cushion.\n",
            }
        ],
    }

    r_val = client.post("/vocab/runs/validate", json=payload)
    assert r_val.status_code == 200
    assert r_val.json()["valid"] is True

    r_run = client.post("/vocab/runs", json=payload)
    assert r_run.status_code == 200
    run_id = r_run.json()["run"]["run_id"]

    r_cands = client.get(f"/vocab/runs/{run_id}/candidates")
    assert r_cands.status_code == 200
    assert r_cands.json()["total"] > 0

    r_csv = client.get(f"/vocab/runs/{run_id}/export?format=csv")
    assert r_csv.status_code == 200
    assert "pref_label" in r_csv.text

    # Promote requires API key with ontology.publish/review scope
    r_unauth = client.post(f"/vocab/runs/{run_id}/promote", json={"domain": "escrow"})
    assert r_unauth.status_code == 401

    r_key = client.post(
        "/ontology/keys",
        json={"label": "test-steward", "scopes": ["ontology.publish"]},
    )
    assert r_key.status_code == 200
    raw_key = r_key.json()["api_key"]
    r_prom = client.post(
        f"/vocab/runs/{run_id}/promote",
        headers={"X-API-Key": raw_key},
        json={"domain": "escrow"},
    )
    assert r_prom.status_code == 200
    assert r_prom.json()["promoted_count"] > 0
