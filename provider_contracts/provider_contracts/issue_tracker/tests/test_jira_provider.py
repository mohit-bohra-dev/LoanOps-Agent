"""Offline unit tests for JiraIssueTrackerProvider using httpx.MockTransport.

All assertions run with zero external credentials.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from provider_contracts.issue_tracker._base import (
    IssueTrackerError,
    IssueTrackerUnavailable,
)
from provider_contracts.issue_tracker.jira import JiraIssueTrackerProvider

# ---------------------------------------------------------------------------
# Shared fixtures helpers
# ---------------------------------------------------------------------------

_SEARCH_RESPONSE: dict[str, Any] = {
    "total": 1,
    "issues": [
        {
            "key": "ESC-101",
            "fields": {
                "summary": "Escrow rounding off by 1 cent",
                "description": "Annual analysis rounds monthly shortage prematurely.",
                "status": {"name": "Resolved"},
                "resolution": {"name": "Fixed"},
                "resolutiondate": "2026-10-01T12:00:00Z",
                "comment": {
                    "comments": [
                        {
                            "id": "c1",
                            # author has accountId (no name/email stored)
                            "author": {"accountId": "5b10a2844c20165700ffe9ac"},
                            "body": "Root cause: intermediate float rounding.",
                            "created": "2026-10-01T10:00:00Z",
                        }
                    ]
                },
                "issuelinks": [
                    {"outwardIssue": {"key": "ESC-102"}},
                ],
                "components": [{"name": "escrow"}],
                "labels": [],
                "environment": "prod",
            },
        }
    ],
}

_ISSUE_RESPONSE: dict[str, Any] = {
    "key": "ESC-101",
    "fields": {
        "summary": "Escrow rounding off by 1 cent",
        "description": "Annual analysis rounds monthly shortage prematurely.",
        "status": {"name": "done"},
        "resolution": {"name": "Fixed"},
        "resolutiondate": "2026-10-01T12:00:00Z",
        "comment": {"comments": []},
        "issuelinks": [],
        "components": [],
        "labels": ["escrow"],
        "environment": None,
    },
}


# ---------------------------------------------------------------------------
# MockTransport builder
# ---------------------------------------------------------------------------

def _build_transport(routes: dict[str, Any]) -> httpx.MockTransport:
    """Create a MockTransport that dispatches by URL path prefix."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        for key, payload in routes.items():
            if key in path:
                if payload is None:
                    return httpx.Response(404, json={"errorMessages": ["Not found"]})
                if isinstance(payload, int):
                    return httpx.Response(payload)
                return httpx.Response(200, json=payload)
        return httpx.Response(404, json={"errorMessages": ["Not found"]})

    return httpx.MockTransport(handler)


def _make_provider(routes: dict[str, Any]) -> JiraIssueTrackerProvider:
    return JiraIssueTrackerProvider(
        base_url="https://jira.local",
        token="test-token",
        project_keys=["ESC"],
        transport=_build_transport(routes),
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_search_resolved_issues_returns_records() -> None:
    provider = _make_provider({"search": _SEARCH_RESPONSE})
    results = await provider.search_resolved_issues()
    assert len(results) == 1
    issue = results[0]
    assert issue.key == "ESC-101"
    assert issue.resolution == "Fixed"
    assert issue.app_hint == "escrow"
    assert issue.environment == "prod"
    assert issue.resolved_at == "2026-10-01T12:00:00Z"
    assert len(issue.comments) == 1
    assert issue.linked_keys == ("ESC-102",)


@pytest.mark.asyncio
async def test_comment_pii_scrubbed() -> None:
    """Author role must be a synthetic handle, not contain a real name or email."""
    provider = _make_provider({"search": _SEARCH_RESPONSE})
    results = await provider.search_resolved_issues()
    comment = results[0].comments[0]
    # Must NOT contain ":" (email pattern) or look like a full name
    assert "@" not in comment.author_role
    assert comment.author_role.startswith("eng-")
    # Deterministic tail from accountId "...ffe9ac"
    assert comment.author_role == "eng-fe9ac"


@pytest.mark.asyncio
async def test_search_with_text_query() -> None:
    provider = _make_provider({"search": _SEARCH_RESPONSE})
    results = await provider.search_resolved_issues(query="rounding")
    assert results[0].key == "ESC-101"


@pytest.mark.asyncio
async def test_search_limit_applied() -> None:
    many_issues = {
        "issues": [
            {
                "key": f"ESC-{i}",
                "fields": {
                    "summary": f"Issue {i}",
                    "description": "",
                    "status": {"name": "resolved"},
                    "resolution": {"name": "Fixed"},
                    "resolutiondate": "2026-01-01T00:00:00Z",
                    "comment": {"comments": []},
                    "issuelinks": [],
                    "components": [],
                    "labels": [],
                    "environment": None,
                },
            }
            for i in range(20)
        ]
    }
    provider = _make_provider({"search": many_issues})
    results = await provider.search_resolved_issues(limit=5)
    assert len(results) == 5


@pytest.mark.asyncio
async def test_get_issue_returns_record() -> None:
    provider = _make_provider({"issue/ESC-101": _ISSUE_RESPONSE})
    issue = await provider.get_issue("esc-101")
    assert issue is not None
    assert issue.key == "ESC-101"
    assert issue.app_hint == "escrow"   # from labels fallback


@pytest.mark.asyncio
async def test_get_issue_not_found_returns_none() -> None:
    provider = _make_provider({"issue/NOPE-999": None})
    issue = await provider.get_issue("NOPE-999")
    assert issue is None


@pytest.mark.asyncio
async def test_auth_error_raises_issue_tracker_error() -> None:
    provider = _make_provider({"search": 401})
    with pytest.raises(IssueTrackerError, match="401"):
        await provider.search_resolved_issues()


@pytest.mark.asyncio
async def test_forbidden_raises_issue_tracker_error() -> None:
    provider = _make_provider({"search": 403})
    with pytest.raises(IssueTrackerError, match="403"):
        await provider.search_resolved_issues()


@pytest.mark.asyncio
async def test_network_error_raises_unavailable() -> None:
    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.NetworkError("Connection refused")

    provider = JiraIssueTrackerProvider(
        base_url="https://jira.local",
        token="tok",
        transport=httpx.MockTransport(failing_handler),
    )
    with pytest.raises(IssueTrackerUnavailable):
        await provider.search_resolved_issues()


@pytest.mark.asyncio
async def test_timeout_raises_unavailable() -> None:
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timed out", request=request)

    provider = JiraIssueTrackerProvider(
        base_url="https://jira.local",
        token="tok",
        transport=httpx.MockTransport(timeout_handler),
    )
    with pytest.raises(IssueTrackerUnavailable, match="timed out"):
        await provider.search_resolved_issues()


@pytest.mark.asyncio
async def test_adf_body_flattened() -> None:
    """ADF-format body in Jira v3 is flattened to plain text."""
    adf_body: dict[str, Any] = {
        "version": 1,
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "Root cause:"},
                    {"type": "text", "text": " rounding drift"},
                ],
            }
        ],
    }
    response: dict[str, Any] = {
        "total": 1,
        "issues": [
            {
                "key": "ESC-200",
                "fields": {
                    "summary": "ADF test",
                    "description": adf_body,
                    "status": {"name": "resolved"},
                    "resolution": {"name": "Fixed"},
                    "resolutiondate": "2026-01-01T00:00:00Z",
                    "comment": {
                        "comments": [
                            {
                                "id": "c2",
                                "author": {"accountId": "abc123"},
                                "body": adf_body,
                                "created": "2026-01-01T00:00:00Z",
                            }
                        ]
                    },
                    "issuelinks": [],
                    "components": [],
                    "labels": [],
                    "environment": None,
                },
            }
        ],
    }
    provider = _make_provider({"search": response})
    results = await provider.search_resolved_issues()
    assert len(results) == 1
    assert "rounding drift" in results[0].description
    assert "rounding drift" in results[0].comments[0].body


@pytest.mark.asyncio
async def test_basic_auth_mode() -> None:
    """Basic auth mode must still issue correct HTTP request."""
    provider = JiraIssueTrackerProvider(
        base_url="https://jira.local",
        token="api-token",
        auth_mode="basic",
        username="user@example.com",
        transport=_build_transport({"search": _SEARCH_RESPONSE}),
    )
    results = await provider.search_resolved_issues()
    assert results[0].key == "ESC-101"
    await provider.aclose()


@pytest.mark.asyncio
async def test_aclose_idempotent() -> None:
    provider = _make_provider({"search": _SEARCH_RESPONSE})
    await provider.aclose()
    await provider.aclose()  # second close must not raise
