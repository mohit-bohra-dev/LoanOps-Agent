"""Fixture-backed read-only issue tracker provider (zero credentials)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ._base import (
    RESOLVED_STATUSES,
    AbstractIssueTrackerProvider,
    IssueComment,
    IssueRecord,
    IssueRemoteLink,
    IssueTrackerUnavailable,
)


def _parse_remote_link(raw: dict[str, Any]) -> IssueRemoteLink:
    raw_obj = raw.get("object")
    obj: dict[str, Any] = raw_obj if isinstance(raw_obj, dict) else raw
    raw_app = raw.get("application")
    app: dict[str, Any] = raw_app if isinstance(raw_app, dict) else {}
    return IssueRemoteLink(
        id=str(raw.get("id", "")),
        url=str(obj.get("url", raw.get("url", ""))),
        title=str(obj.get("title", raw.get("title", ""))),
        relationship=str(raw.get("relationship", "")),
        application_name=str(app.get("name", raw.get("application_name", ""))),
    )


def _parse_comment(raw: dict[str, Any]) -> IssueComment:
    return IssueComment(
        id=str(raw["id"]),
        author_role=str(raw.get("author_role", "eng")),
        body=str(raw["body"]),
        created_at=str(raw.get("created_at", "")),
    )


def _parse_issue(raw: dict[str, Any]) -> IssueRecord:
    comments = tuple(_parse_comment(c) for c in raw.get("comments", []))
    linked = tuple(str(k) for k in raw.get("linked_keys", []))
    remote_links = tuple(
        _parse_remote_link(rl) for rl in raw.get("remote_links", []) if isinstance(rl, dict)
    )
    rc_seed = raw.get("root_cause_seed")
    learn_seed = raw.get("learning_seed")
    return IssueRecord(
        key=str(raw["key"]),
        summary=str(raw["summary"]),
        description=str(raw.get("description", "")),
        status=str(raw.get("status", "Open")),
        resolution=str(raw["resolution"]) if raw.get("resolution") is not None else None,
        app_hint=str(raw["app_hint"]) if raw.get("app_hint") is not None else None,
        environment=str(raw["environment"]) if raw.get("environment") is not None else None,
        resolved_at=str(raw["resolved_at"]) if raw.get("resolved_at") is not None else None,
        comments=comments,
        linked_keys=linked,
        remote_links=remote_links,
        root_cause_seed=dict(rc_seed) if isinstance(rc_seed, dict) else None,
        learning_seed=dict(learn_seed) if isinstance(learn_seed, dict) else None,
    )


class FixtureIssueTrackerProvider(AbstractIssueTrackerProvider):
    """Reads synthetic issue JSON files from a local fixture directory."""

    def __init__(self, fixtures_dir: str | Path = "data/fixtures/jira") -> None:
        self._dir = Path(fixtures_dir)

    def _load_all(self) -> list[IssueRecord]:
        if not self._dir.exists():
            raise IssueTrackerUnavailable(f"Fixtures directory not found: {self._dir}")
        records: list[IssueRecord] = []
        for path in sorted(self._dir.glob("*.json")):
            payload = json.loads(path.read_text(encoding="utf-8"))
            items = payload if isinstance(payload, list) else payload.get("issues", [])
            for item in items:
                if isinstance(item, dict) and "key" in item:
                    records.append(_parse_issue(item))
        return records

    async def search_issues(
        self,
        query: str | None = None,
        *,
        statuses: frozenset[str] | None = None,
        limit: int = 50,
    ) -> list[IssueRecord]:
        issues = self._load_all()
        if statuses is not None:
            allowed = {s.strip().lower() for s in statuses}
            issues = [i for i in issues if i.status.strip().lower() in allowed]
        if query:
            needle = query.strip().lower()
            issues = [
                i
                for i in issues
                if needle in i.key.lower()
                or needle in i.summary.lower()
                or needle in i.description.lower()
                or (i.app_hint and needle in i.app_hint.lower())
            ]
        return issues[:limit]

    async def search_resolved_issues(
        self,
        query: str | None = None,
        *,
        limit: int = 50,
    ) -> list[IssueRecord]:
        return await self.search_issues(query, statuses=RESOLVED_STATUSES, limit=limit)

    async def get_issue(self, key: str) -> IssueRecord | None:
        target = key.strip().upper()
        for issue in self._load_all():
            if issue.key.strip().upper() == target:
                return issue
        return None

    async def get_remote_links(self, issue_key: str) -> list[IssueRemoteLink]:
        issue = await self.get_issue(issue_key)
        return list(issue.remote_links) if issue is not None else []
