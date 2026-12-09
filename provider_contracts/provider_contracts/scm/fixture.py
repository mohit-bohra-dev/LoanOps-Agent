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
    return MergeRequestRecord(
        id=str(raw["id"]),
        title=str(raw["title"]),
        description=str(raw.get("description", "")),
        state=str(raw.get("state", "opened")),
        web_url=str(raw.get("web_url", "")),
        changed_files=files,
        notes=notes,
        merged_at=str(raw["merged_at"]) if raw.get("merged_at") is not None else None,
    )


def _contains_issue_key(mr: MergeRequestRecord, issue_key: str) -> bool:
    key = issue_key.strip()
    if not key:
        return False
    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(key)}(?![A-Za-z0-9])", re.IGNORECASE)
    return bool(pattern.search(mr.title) or pattern.search(mr.description))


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
            if mr.id.strip().upper() == target:
                return mr
        return None

    async def get_changed_files(self, mr_id: str) -> list[str]:
        mr = await self.get_merge_request(mr_id)
        return list(mr.changed_files) if mr is not None else []
