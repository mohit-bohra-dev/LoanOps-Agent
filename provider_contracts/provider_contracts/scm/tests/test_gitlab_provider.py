"""Offline unit tests for GitLabScmProvider using httpx.MockTransport.

All assertions run with zero external credentials.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from provider_contracts.scm._base import ScmError, ScmUnavailable
from provider_contracts.scm.gitlab import GitLabScmProvider

# ---------------------------------------------------------------------------
# Shared test data
# ---------------------------------------------------------------------------

_MR_RAW: dict[str, Any] = {
    "id": 9001,
    "iid": 401,
    "project_id": 10,
    "title": "ESC-101: Use Decimal half-up in escrow annual analysis",
    "description": "Fixes ESC-101 rounding drift.",
    "state": "merged",
    "web_url": "https://gitlab.local/escrow/merge_requests/401",
    "merged_at": "2026-10-01T11:45:00Z",
}

_NOTES_RAW: list[dict[str, Any]] = [
    {
        "id": 1001,
        "author": {"id": 42},
        "body": "Verified penny-exact rounding.",
        "created_at": "2026-10-01T11:30:00Z",
    }
]

_DIFFS_RAW: list[dict[str, Any]] = [
    {"new_path": "src/escrow/AnnualAnalysisController.cs", "old_path": ""},
    {"new_path": "src/escrow/EscrowHelper.cs", "old_path": ""},
]


# ---------------------------------------------------------------------------
# MockTransport builder
# ---------------------------------------------------------------------------


def _build_transport(routes: dict[str, Any]) -> httpx.MockTransport:
    """Route by longest matching URL path substring (most specific first).

    Keys ending with ``$`` are treated as suffix anchors:
      ``"/notes$"`` matches paths that END with ``/notes``
      ``"/diffs$"`` matches paths that END with ``/diffs``
    Plain keys remain substring matches, also resolved longest-first.
    """

    def _matches(key: str, path: str) -> bool:
        if key.endswith("$"):
            suffix = key[:-1]
            return path.endswith(suffix) or path == suffix
        return key in path

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        # Anchored keys first, then by length descending.
        anchored = sorted([k for k in routes if k.endswith("$")], key=len, reverse=True)
        plain = sorted([k for k in routes if not k.endswith("$")], key=len, reverse=True)
        for key in anchored + plain:
            if _matches(key, path):
                payload = routes[key]
                if payload is None:
                    return httpx.Response(404, json=[])
                if isinstance(payload, int):
                    return httpx.Response(payload)
                return httpx.Response(200, json=payload)
        return httpx.Response(404, json=[])

    return httpx.MockTransport(handler)


def _make_provider(
    routes: dict[str, Any], project_ids: list[int] | None = None
) -> GitLabScmProvider:
    return GitLabScmProvider(
        base_url="https://gitlab.local",
        token="test-token",
        project_ids=project_ids or [10],
        transport=_build_transport(routes),
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_find_merge_requests_for_issue_returns_records() -> None:
    routes = {
        "/merge_requests": [_MR_RAW],
        "/notes$": _NOTES_RAW,
        "/diffs$": _DIFFS_RAW,
    }
    provider = _make_provider(routes)
    mrs = await provider.find_merge_requests_for_issue("ESC-101")
    assert len(mrs) == 1
    mr = mrs[0]
    assert mr.id == "10!401"
    assert mr.project_id == "10"
    assert mr.iid == "401"
    assert mr.state == "merged"
    assert mr.merged_at == "2026-10-01T11:45:00Z"
    assert "src/escrow/AnnualAnalysisController.cs" in mr.changed_files
    assert len(mr.notes) == 1


@pytest.mark.asyncio
async def test_note_pii_scrubbed() -> None:
    """Author role must be a synthetic handle derived from user id only."""
    routes = {
        "/merge_requests": [_MR_RAW],
        "/notes$": _NOTES_RAW,
        "/diffs$": [],
    }
    provider = _make_provider(routes)
    mrs = await provider.find_merge_requests_for_issue("ESC-101")
    note = mrs[0].notes[0]
    assert note.author_role == "eng-42"
    assert "@" not in note.author_role


@pytest.mark.asyncio
async def test_find_mr_no_match_returns_empty() -> None:
    routes = {
        "/merge_requests": [_MR_RAW],
        "/notes$": [],
        "/diffs$": [],
    }
    provider = _make_provider(routes)
    # "ESC-10" must not match "ESC-101" (word-boundary check)
    mrs = await provider.find_merge_requests_for_issue("ESC-10")
    assert mrs == []


@pytest.mark.asyncio
async def test_get_merge_request_by_iid() -> None:
    routes = {
        "/merge_requests/401": _MR_RAW,
        "/notes$": _NOTES_RAW,
        "/diffs$": _DIFFS_RAW,
    }
    provider = _make_provider(routes)
    mr = await provider.get_merge_request("401")
    assert mr is not None
    assert mr.state == "merged"


@pytest.mark.asyncio
async def test_get_merge_request_by_project_colon_iid() -> None:
    """'project_id:iid' format resolves via per-project endpoint."""
    routes = {
        "/projects/10/merge_requests/401": _MR_RAW,
        "/notes$": _NOTES_RAW,
        "/diffs$": _DIFFS_RAW,
    }
    provider = _make_provider(routes)
    mr = await provider.get_merge_request("10:401")
    assert mr is not None
    assert mr.id == "10!401"
    assert mr.project_id == "10"
    assert mr.iid == "401"


@pytest.mark.asyncio
async def test_get_merge_request_not_found_returns_none() -> None:
    routes: dict[str, Any] = {
        "/merge_requests/999": None,
    }
    provider = _make_provider(routes)
    mr = await provider.get_merge_request("999")
    assert mr is None


@pytest.mark.asyncio
async def test_get_changed_files_returns_list() -> None:
    routes = {
        "/merge_requests/401": _MR_RAW,
        "/notes$": [],
        "/diffs$": _DIFFS_RAW,
    }
    provider = _make_provider(routes)
    files = await provider.get_changed_files("401")
    assert "src/escrow/AnnualAnalysisController.cs" in files
    assert isinstance(files, list)


@pytest.mark.asyncio
async def test_get_changed_files_missing_mr_returns_empty() -> None:
    routes: dict[str, Any] = {"/merge_requests/999": None}
    provider = _make_provider(routes)
    assert await provider.get_changed_files("999") == []


@pytest.mark.asyncio
async def test_auth_error_raises_scm_error() -> None:
    provider = _make_provider({"/merge_requests": 401})
    with pytest.raises(ScmError, match="401"):
        await provider.find_merge_requests_for_issue("ESC-101")


@pytest.mark.asyncio
async def test_forbidden_raises_scm_error() -> None:
    provider = _make_provider({"/merge_requests": 403})
    with pytest.raises(ScmError, match="403"):
        await provider.find_merge_requests_for_issue("ESC-101")


@pytest.mark.asyncio
async def test_network_error_raises_scm_unavailable() -> None:
    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.NetworkError("Connection refused")

    provider = GitLabScmProvider(
        base_url="https://gitlab.local",
        token="tok",
        project_ids=[10],
        transport=httpx.MockTransport(failing_handler),
    )
    with pytest.raises(ScmUnavailable):
        await provider.find_merge_requests_for_issue("ESC-101")


@pytest.mark.asyncio
async def test_timeout_raises_scm_unavailable() -> None:
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timed out", request=request)

    provider = GitLabScmProvider(
        base_url="https://gitlab.local",
        token="tok",
        project_ids=[10],
        transport=httpx.MockTransport(timeout_handler),
    )
    with pytest.raises(ScmUnavailable, match="timed out"):
        await provider.find_merge_requests_for_issue("ESC-101")


@pytest.mark.asyncio
async def test_bearer_auth_mode() -> None:
    routes = {
        "/merge_requests": [_MR_RAW],
        "/notes$": _NOTES_RAW,
        "/diffs$": _DIFFS_RAW,
    }
    provider = GitLabScmProvider(
        base_url="https://gitlab.local",
        token="bearer-tok",
        project_ids=[10],
        auth_mode="bearer",
        transport=_build_transport(routes),
    )
    mrs = await provider.find_merge_requests_for_issue("ESC-101")
    assert mrs[0].id == "10!401"
    await provider.aclose()


@pytest.mark.asyncio
async def test_no_project_ids_uses_global_search() -> None:
    """With no project_ids, the provider falls back to /api/v4/merge_requests."""
    routes = {
        "/merge_requests": [_MR_RAW],
        "/notes$": _NOTES_RAW,
        "/diffs$": _DIFFS_RAW,
    }
    provider = GitLabScmProvider(
        base_url="https://gitlab.local",
        token="tok",
        project_ids=[],
        transport=_build_transport(routes),
    )
    mrs = await provider.find_merge_requests_for_issue("ESC-101")
    assert len(mrs) == 1


@pytest.mark.asyncio
async def test_pagination_stops_on_partial_page() -> None:
    """When a page has fewer items than per_page, pagination stops."""
    # Only 1 item — less than per_page default of 50 — so only 1 request is made.
    routes = {
        "/merge_requests": [_MR_RAW],
        "/notes$": [],
        "/diffs$": [],
    }
    provider = _make_provider(routes)
    mrs = await provider.find_merge_requests_for_issue("ESC-101")
    assert len(mrs) == 1


@pytest.mark.asyncio
async def test_aclose_idempotent() -> None:
    routes: dict[str, Any] = {
        "/merge_requests": [],
    }
    provider = _make_provider(routes)
    await provider.aclose()
    await provider.aclose()  # must not raise
