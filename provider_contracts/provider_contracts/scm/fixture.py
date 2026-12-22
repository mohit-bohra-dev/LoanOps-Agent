"""Fixture-backed read-only SCM provider (zero credentials)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ._base import (
    AbstractScmProvider,
    MergeRequestNote,
    MergeRequestRecord,
    ScmUnavailable,
)


def _parse_note(raw: dict[str, Any]) -> MergeRequestNote:
    return MergeRequestNote(
        id=str(raw["id"]),
        author_role=str(raw.get("author_role", "eng")),
        body=str(raw["body"]),
        created_at=str(raw.get("created_at", "")),
    )


def _parse_mr(raw: dict[str, Any]) -> MergeRequestRecord:
    notes = tuple(_parse_note(n) for n in raw.get("notes", []))
    files = tuple(str(f) for f in raw.get("changed_files", []))
    commits = tuple(str(c) for c in raw.get("commit_messages", []))
    related = tuple(str(k) for k in raw.get("related_issue_keys", []))
    project_id = str(raw.get("project_id", ""))
    iid = str(raw.get("iid", ""))
    raw_id = str(raw.get("id", ""))
    if not raw_id and project_id and iid:
        raw_id = f"{project_id}!{iid}"
    return MergeRequestRecord(
        id=raw_id,
        title=str(raw["title"]),
        description=str(raw.get("description", "")),
        state=str(raw.get("state", "opened")),
        web_url=str(raw.get("web_url", "")),
        changed_files=files,
        notes=notes,
        merged_at=str(raw["merged_at"]) if raw.get("merged_at") is not None else None,
        project_id=project_id,
        iid=iid,
        source_branch=str(raw.get("source_branch", "")),
        commit_messages=commits,
        related_issue_keys=related,
        updated_at=str(raw["updated_at"]) if raw.get("updated_at") is not None else None,
    )


def _text_has_issue_key(text: str, issue_key: str) -> bool:
    key = issue_key.strip()
    if not key or not text:
        return False
    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(key)}(?![A-Za-z0-9])", re.IGNORECASE)
    return bool(pattern.search(text))


def _contains_issue_key(mr: MergeRequestRecord, issue_key: str) -> bool:
    return _text_has_issue_key(mr.title, issue_key) or _text_has_issue_key(mr.description, issue_key)


class FixtureScmProvider(AbstractScmProvider):
    """Reads synthetic merge-request JSON files from a local fixture directory."""

    def __init__(self, fixtures_dir: str | Path = "data/fixtures/gitlab") -> None:
        self._dir = Path(fixtures_dir)

    def _load_all(self) -> list[MergeRequestRecord]:
        if not self._dir.exists():
            raise ScmUnavailable(f"Fixtures directory not found: {self._dir}")
        records: list[MergeRequestRecord] = []
        for path in sorted(self._dir.glob("*.json")):
            payload = json.loads(path.read_text(encoding="utf-8"))
            items = payload if isinstance(payload, list) else payload.get("merge_requests", [])
            for item in items:
                if isinstance(item, dict) and "id" in item:
                    records.append(_parse_mr(item))
        return records

    async def search_merge_requests(
        self,
        query: str | None = None,
        *,
        states: frozenset[str] | None = None,
        limit: int = 50,
    ) -> list[MergeRequestRecord]:
        mrs = self._load_all()
        if states is not None:
            allowed = {s.strip().lower() for s in states}
            mrs = [mr for mr in mrs if mr.state.strip().lower() in allowed]
        if query:
            needle = query.strip().lower()
            mrs = [
                mr
                for mr in mrs
                if needle in mr.id.lower()
                or needle in mr.title.lower()
                or needle in mr.description.lower()
                or any(needle in f.lower() for f in mr.changed_files)
            ]
        return mrs[:limit]

    async def find_merge_requests_for_issue(
        self,
        issue_key: str,
    ) -> list[MergeRequestRecord]:
        return [mr for mr in self._load_all() if _contains_issue_key(mr, issue_key)]

    async def get_merge_request(self, mr_id: str) -> MergeRequestRecord | None:
        target = mr_id.strip().upper()
        for mr in self._load_all():
            if mr.id.strip().upper() == target or mr.composite_id.strip().upper() == target:
                return mr
        return None

    async def get_changed_files(self, mr_id: str) -> list[str]:
        mr = await self.get_merge_request(mr_id)
        return list(mr.changed_files) if mr is not None else []

    async def find_merge_requests_by_branch_key(
        self,
        issue_key: str,
        *,
        project_ids: tuple[str, ...] | list[str] = (),
    ) -> list[MergeRequestRecord]:
        allowed = {str(p).strip() for p in project_ids if str(p).strip()}
        return [
            mr
            for mr in self._load_all()
            if (not allowed or mr.project_id in allowed)
            and _text_has_issue_key(mr.source_branch, issue_key)
        ]

    async def search_commits_for_issue(
        self,
        issue_key: str,
        *,
        project_ids: tuple[str, ...] | list[str] = (),
    ) -> list[MergeRequestRecord]:
        allowed = {str(p).strip() for p in project_ids if str(p).strip()}
        return [
            mr
            for mr in self._load_all()
            if (not allowed or mr.project_id in allowed)
            and any(_text_has_issue_key(msg, issue_key) for msg in mr.commit_messages)
        ]

    async def get_related_issues_for_mr(self, mr_id: str) -> list[str]:
        mr = await self.get_merge_request(mr_id)
        return list(mr.related_issue_keys) if mr is not None else []
