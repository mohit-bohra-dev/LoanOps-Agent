"""R0.3: approved_only filters all four EAKG query tools."""

from __future__ import annotations

import json
from typing import Any

import pytest
from packages.common.settings import CapabilityKgConfig, Settings
from packages.tools.eakg_tools import _approved_only_rows, dispatch_eakg_tool


def test_approved_only_helper() -> None:
    rows = [
        {"id": "a", "review_status": "approved"},
        {"id": "b", "review_status": "pending_review"},
        {"id": "c", "review_status": ""},
    ]
    assert len(_approved_only_rows(rows, enabled=False)) == 3
    kept = _approved_only_rows(rows, enabled=True)
    assert [r["id"] for r in kept] == ["a"]


@pytest.mark.asyncio
async def test_dispatch_filters_when_flag_on(monkeypatch: pytest.MonkeyPatch) -> None:
    mixed = [
        {"id": "pay", "review_status": "approved", "http_method": "GET"},
        {"id": "draft", "review_status": "pending_review", "http_method": "GET"},
    ]
    impacts = [
        {"kind": "callsOperation", "review_status": "approved"},
        {"kind": "callsOperation", "review_status": "discovered"},
    ]

    async def _search(*_a: Any, **_k: Any) -> list[dict[str, Any]]:
        return list(mixed)

    async def _explain(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"id": "draft", "review_status": "pending_review"}

    async def _find(*_a: Any, **_k: Any) -> list[dict[str, Any]]:
        return list(mixed)

    async def _impact(*_a: Any, **_k: Any) -> list[dict[str, Any]]:
        return list(impacts)

    monkeypatch.setattr("packages.tools.eakg_tools.search_capabilities", _search)
    monkeypatch.setattr("packages.tools.eakg_tools.explain_capability", _explain)
    monkeypatch.setattr("packages.tools.eakg_tools.find_providers", _find)
    monkeypatch.setattr("packages.tools.eakg_tools.impact_of_change", _impact)

    settings_on = Settings(capability_kg=CapabilityKgConfig(approved_only=True))
    settings_off = Settings(capability_kg=CapabilityKgConfig(approved_only=False))
    fake_store = object()

    search_on = json.loads(
        await dispatch_eakg_tool(
            "search_capabilities",
            {"query": "pay"},
            settings=settings_on,
            graph_store=fake_store,  # type: ignore[arg-type]
        )
    )
    assert [r["id"] for r in search_on] == ["pay"]

    search_off = json.loads(
        await dispatch_eakg_tool(
            "search_capabilities",
            {"query": "pay"},
            settings=settings_off,
            graph_store=fake_store,  # type: ignore[arg-type]
        )
    )
    assert len(search_off) == 2

    explain_on = json.loads(
        await dispatch_eakg_tool(
            "explain_capability",
            {"capability_id": "draft"},
            settings=settings_on,
            graph_store=fake_store,  # type: ignore[arg-type]
        )
    )
    assert explain_on.get("error") == "not found"

    find_on = json.loads(
        await dispatch_eakg_tool(
            "find_providers",
            {"query": "pay"},
            settings=settings_on,
            graph_store=fake_store,  # type: ignore[arg-type]
        )
    )
    assert [r["id"] for r in find_on] == ["pay"]

    impact_on = json.loads(
        await dispatch_eakg_tool(
            "impact_of_change",
            {"target": "pay"},
            settings=settings_on,
            graph_store=fake_store,  # type: ignore[arg-type]
        )
    )
    assert len(impact_on) == 1
    assert impact_on[0]["review_status"] == "approved"
