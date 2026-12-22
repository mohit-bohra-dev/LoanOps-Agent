"""Live read-only GitLab SCM provider.

Uses the GitLab REST API v4 over HTTPS.
Only GET requests are issued — no POST/PUT/DELETE writes.

PII policy: author usernames and email addresses are NEVER stored.
Notes use a synthetic role handle derived from a numeric user id.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

import httpx

from ._base import (
    AbstractScmProvider,
    MergeRequestNote,
    MergeRequestRecord,
    ScmError,
    ScmUnavailable,
)

# ---------------------------------------------------------------------------
# PII sanitisation
# ---------------------------------------------------------------------------

def _role_handle(user_id: int | str | None) -> str:
    """Return a PII-free role handle from a numeric GitLab user id.

    E.g.  12345 → "eng-12345"
    """
    if user_id is None:
        return "eng-unknown"
    return f"eng-{user_id}"


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

_ISSUE_KEY_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _issue_key_pattern(issue_key: str) -> re.Pattern[str]:
    if issue_key not in _ISSUE_KEY_RE_CACHE:
        _ISSUE_KEY_RE_CACHE[issue_key] = re.compile(
            rf"(?<![A-Za-z0-9]){re.escape(issue_key)}(?![A-Za-z0-9])",
            re.IGNORECASE,
        )
    return _ISSUE_KEY_RE_CACHE[issue_key]


def _references_key(text: str, issue_key: str) -> bool:
    return bool(_issue_key_pattern(issue_key).search(text))


def _parse_note(raw: dict[str, Any]) -> MergeRequestNote:
    author = raw.get("author") or {}
    user_id = author.get("id")
    return MergeRequestNote(
        id=str(raw.get("id", "")),
        author_role=_role_handle(user_id),
        body=str(raw.get("body") or ""),
        created_at=str(raw.get("created_at") or ""),
    )


def _parse_mr(
    raw: dict[str, Any],
    changed_files: tuple[str, ...] = (),
    notes: tuple[MergeRequestNote, ...] = (),
    commit_messages: tuple[str, ...] = (),
    related_issue_keys: tuple[str, ...] = (),
) -> MergeRequestRecord:
    project_id = str(raw.get("project_id") or "")
    iid = str(raw.get("iid") or raw.get("id") or "")
    composite = f"{project_id}!{iid}" if project_id and iid else iid
    return MergeRequestRecord(
        id=composite,
        title=str(raw.get("title") or ""),
        description=str(raw.get("description") or ""),
        state=str(raw.get("state") or ""),
        web_url=str(raw.get("web_url") or ""),
        changed_files=changed_files,
        notes=notes,
        merged_at=raw.get("merged_at"),
        project_id=project_id,
        iid=iid,
        source_branch=str(raw.get("source_branch") or ""),
        commit_messages=commit_messages,
        related_issue_keys=related_issue_keys,
        updated_at=raw.get("updated_at"),
    )


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------

class GitLabScmProvider(AbstractScmProvider):
    """Read-only GitLab REST API v4 provider.

    Supports:
    - Private token header (PRIVATE-TOKEN)
    - Bearer token (Authorization: Bearer …)

    Group or project scoping:
    - ``project_ids``: list of numeric project ids to search within.
      If empty, searches all projects accessible to the token.

    All HTTP calls are GET-only.
    """

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        project_ids: list[int] | None = None,
        auth_mode: str = "private_token",   # "private_token" | "bearer"
        timeout_seconds: float = 30.0,
        per_page: int = 50,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._project_ids: list[int] = list(project_ids or [])
        self._timeout = timeout_seconds
        self._per_page = min(max(per_page, 1), 100)

        headers: dict[str, str] = {"Accept": "application/json"}
        if auth_mode == "bearer":
            headers["Authorization"] = f"Bearer {token}"
        else:
            headers["PRIVATE-TOKEN"] = token

        client_kwargs: dict[str, Any] = {
            "headers": headers,
            "timeout": httpx.Timeout(timeout_seconds),
            "follow_redirects": True,
        }
        if transport is not None:
            client_kwargs["transport"] = transport

        self._client = httpx.AsyncClient(**client_kwargs)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _api_url(self, path: str) -> str:
        return f"{self._base}/api/v4/{path.lstrip('/')}"

    @staticmethod
    def _encode_project(project_id: int) -> str:
        return str(project_id)

    async def _get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        try:
            resp = await self._client.get(url, params=params)
        except httpx.TimeoutException as exc:
            raise ScmUnavailable(f"GitLab request timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise ScmUnavailable(f"GitLab network error: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ScmError(f"GitLab HTTP error: {exc}") from exc

        if resp.status_code == 401:
            raise ScmError("GitLab authentication failed (401)")
        if resp.status_code == 403:
            raise ScmError("GitLab authorisation denied (403)")
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise ScmError(
                f"GitLab returned HTTP {resp.status_code}: {resp.text[:200]}"
            )
        return resp.json()

    async def _get_all_pages(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        max_pages: int = 10,
    ) -> list[dict[str, Any]]:
        """Fetch up to ``max_pages`` pages via Link header pagination."""
        base_params: dict[str, Any] = dict(params or {})
        base_params.setdefault("per_page", self._per_page)
        base_params["page"] = 1
        results: list[dict[str, Any]] = []
        for _ in range(max_pages):
            data = await self._get_json(url, params=base_params)
            if not isinstance(data, list):
                break
            results.extend(data)
            if len(data) < self._per_page:
                break
            base_params["page"] = base_params["page"] + 1
        return results

    async def _fetch_mr_notes(self, project_id: int, mr_iid: str) -> list[dict[str, Any]]:
        url = self._api_url(
            f"projects/{self._encode_project(project_id)}"
            f"/merge_requests/{mr_iid}/notes"
        )
        return await self._get_all_pages(url, params={"sort": "asc"})

    async def _fetch_mr_changes(
        self, project_id: int, mr_iid: str
    ) -> list[str]:
        """Return changed file paths for an MR via /diffs endpoint."""
        url = self._api_url(
            f"projects/{self._encode_project(project_id)}"
            f"/merge_requests/{mr_iid}/diffs"
        )
        data = await self._get_all_pages(url)
        return [str(d["new_path"]) for d in data if isinstance(d, dict) and d.get("new_path")]

    async def _search_mrs_in_project(
        self,
        project_id: int,
        issue_key: str,
    ) -> list[MergeRequestRecord]:
        """Search MRs within a single project whose title/description reference issue_key."""
        url = self._api_url(
            f"projects/{self._encode_project(project_id)}/merge_requests"
        )
        params: dict[str, Any] = {
            "search": issue_key,
            "in": "title,description",
            "scope": "all",
        }
        raw_mrs: list[dict[str, Any]] = await self._get_all_pages(url, params=params)
        records: list[MergeRequestRecord] = []
        for raw in raw_mrs:
            title = str(raw.get("title") or "")
            desc = str(raw.get("description") or "")
            if not (_references_key(title, issue_key) or _references_key(desc, issue_key)):
                continue
            mr_iid = str(raw.get("iid") or raw.get("id") or "")
            # Fetch diffs and notes lazily
            changed_files = tuple(await self._fetch_mr_changes(project_id, mr_iid))
            raw_notes = await self._fetch_mr_notes(project_id, mr_iid)
            notes = tuple(_parse_note(n) for n in raw_notes if isinstance(n, dict))
            records.append(_parse_mr(raw, changed_files=changed_files, notes=notes))
        return records

    # ------------------------------------------------------------------
    # AbstractScmProvider
    # ------------------------------------------------------------------

    async def search_merge_requests(
        self,
        query: str | None = None,
        *,
        states: frozenset[str] | None = None,
        limit: int = 50,
    ) -> list[MergeRequestRecord]:
        """Search MRs across configured projects (or globally) with optional state filter."""
        params: dict[str, Any] = {"scope": "all"}
        if query:
            params["search"] = query
            params["in"] = "title,description"
        allowed = {s.strip().lower() for s in states} if states is not None else None
        if allowed and len(allowed) == 1:
            params["state"] = next(iter(allowed))

        raw_mrs: list[dict[str, Any]] = []
        if self._project_ids:
            for pid in self._project_ids:
                url = self._api_url(f"projects/{self._encode_project(pid)}/merge_requests")
                raw_mrs.extend(await self._get_all_pages(url, params=params))
        else:
            raw_mrs = await self._get_all_pages(self._api_url("merge_requests"), params=params)

        records: list[MergeRequestRecord] = []
        for raw in raw_mrs:
            state = str(raw.get("state") or "").strip().lower()
            if allowed is not None and state not in allowed:
                continue
            project_id = int(raw.get("project_id") or 0)
            mr_iid = str(raw.get("iid") or raw.get("id") or "")
            changed_files: tuple[str, ...] = ()
            notes: tuple[MergeRequestNote, ...] = ()
            if project_id and mr_iid:
                changed_files = tuple(await self._fetch_mr_changes(project_id, mr_iid))
                raw_notes = await self._fetch_mr_notes(project_id, mr_iid)
                notes = tuple(_parse_note(n) for n in raw_notes if isinstance(n, dict))
            records.append(_parse_mr(raw, changed_files=changed_files, notes=notes))
            if len(records) >= limit:
                break
        return records[:limit]

    async def find_merge_requests_for_issue(
        self,
        issue_key: str,
    ) -> list[MergeRequestRecord]:
        """Return MRs whose title or description reference ``issue_key``.

        Searches each configured project (or all accessible projects if none set).
        """
        if self._project_ids:
            results: list[MergeRequestRecord] = []
            for pid in self._project_ids:
                results.extend(await self._search_mrs_in_project(pid, issue_key))
            return results

        # No explicit projects: search globally via /merge_requests
        url = self._api_url("merge_requests")
        params: dict[str, Any] = {
            "search": issue_key,
            "in": "title,description",
            "scope": "all",
        }
        raw_mrs = await self._get_all_pages(url, params=params)
        records: list[MergeRequestRecord] = []
        for raw in raw_mrs:
            title = str(raw.get("title") or "")
            desc = str(raw.get("description") or "")
            if not (_references_key(title, issue_key) or _references_key(desc, issue_key)):
                continue
            project_id: int = int(raw.get("project_id") or 0)
            mr_iid = str(raw.get("iid") or raw.get("id") or "")
            changed_files = tuple(await self._fetch_mr_changes(project_id, mr_iid))
            raw_notes = await self._fetch_mr_notes(project_id, mr_iid)
            notes = tuple(_parse_note(n) for n in raw_notes if isinstance(n, dict))
            records.append(_parse_mr(raw, changed_files=changed_files, notes=notes))
        return records

    async def get_merge_request(self, mr_id: str) -> MergeRequestRecord | None:
        """Fetch a single MR by IID.

        When ``project_ids`` is configured, searches each project.
        When not configured, ``mr_id`` must be a fully-qualified path like
        ``"{project_id}:{iid}"``; falls back to treating it as a bare iid in
        the global namespace (not supported by GitLab API — returns None).
        """
        # Try "project_id!iid" or "project_id:iid" format first
        sep = "!" if "!" in mr_id else (":" if ":" in mr_id else None)
        if sep is not None:
            pid_str, iid = mr_id.split(sep, 1)
            pid = int(pid_str)
            url = self._api_url(
                f"projects/{self._encode_project(pid)}/merge_requests/{iid}"
            )
            raw = await self._get_json(url)
            if raw is None:
                return None
            project_id = int(raw.get("project_id") or pid)
            iid_str = str(raw.get("iid") or iid)
            changed_files = tuple(await self._fetch_mr_changes(project_id, iid_str))
            raw_notes = await self._fetch_mr_notes(project_id, iid_str)
            notes = tuple(_parse_note(n) for n in raw_notes if isinstance(n, dict))
            return _parse_mr(raw, changed_files=changed_files, notes=notes)

        # Try each configured project
        for pid in self._project_ids:
            url = self._api_url(
                f"projects/{self._encode_project(pid)}/merge_requests/{mr_id}"
            )
            raw = await self._get_json(url)
            if raw is None:
                continue
            iid_str = str(raw.get("iid") or mr_id)
            changed_files = tuple(await self._fetch_mr_changes(pid, iid_str))
            raw_notes = await self._fetch_mr_notes(pid, iid_str)
            notes = tuple(_parse_note(n) for n in raw_notes if isinstance(n, dict))
            return _parse_mr(raw, changed_files=changed_files, notes=notes)
        return None

    async def get_changed_files(self, mr_id: str) -> list[str]:
        mr = await self.get_merge_request(mr_id)
        return list(mr.changed_files) if mr is not None else []

    async def _fetch_mr_commits(self, project_id: int, mr_iid: str) -> tuple[str, ...]:
        url = self._api_url(
            f"projects/{self._encode_project(project_id)}/merge_requests/{mr_iid}/commits"
        )
        data = await self._get_all_pages(url, max_pages=3)
        return tuple(
            str(c.get("message") or c.get("title") or "")
            for c in data
            if isinstance(c, dict) and (c.get("message") or c.get("title"))
        )

    async def find_merge_requests_by_branch_key(
        self,
        issue_key: str,
        *,
        project_ids: tuple[str, ...] | list[str] = (),
    ) -> list[MergeRequestRecord]:
        # Only search explicitly mapped project_ids (never fall back to self._project_ids).
        pids = [int(p) for p in project_ids if str(p).strip().isdigit()]
        if not pids:
            return []
        results: list[MergeRequestRecord] = []
        for pid in pids:
            url = self._api_url(f"projects/{self._encode_project(pid)}/merge_requests")
            raw_mrs = await self._get_all_pages(url, params={"scope": "all"}, max_pages=3)
            for raw in raw_mrs:
                branch = str(raw.get("source_branch") or "")
                if not _references_key(branch, issue_key):
                    continue
                iid_str = str(raw.get("iid") or raw.get("id") or "")
                changed_files = tuple(await self._fetch_mr_changes(pid, iid_str))
                raw_notes = await self._fetch_mr_notes(pid, iid_str)
                notes = tuple(_parse_note(n) for n in raw_notes if isinstance(n, dict))
                results.append(_parse_mr(raw, changed_files=changed_files, notes=notes))
        return results

    async def search_commits_for_issue(
        self,
        issue_key: str,
        *,
        project_ids: tuple[str, ...] | list[str] = (),
    ) -> list[MergeRequestRecord]:
        # Only search explicitly mapped project_ids (never fall back to self._project_ids).
        pids = [int(p) for p in project_ids if str(p).strip().isdigit()]
        if not pids:
            return []
        results: list[MergeRequestRecord] = []
        max_commits = 25
        for pid in pids:
            search_url = self._api_url(f"projects/{self._encode_project(pid)}/search")
            raw_commits = await self._get_all_pages(
                search_url, params={"scope": "commits", "search": issue_key}, max_pages=2
            )
            seen_iids: set[str] = set()
            for commit in raw_commits[:max_commits]:
                sha = str(commit.get("id") or "")
                if not sha:
                    continue
                mr_url = self._api_url(
                    f"projects/{self._encode_project(pid)}/repository/commits/{sha}/merge_requests"
                )
                mrs = await self._get_json(mr_url)
                if not isinstance(mrs, list):
                    continue
                for raw in mrs:
                    if not isinstance(raw, dict):
                        continue
                    iid_str = str(raw.get("iid") or "")
                    if not iid_str or iid_str in seen_iids:
                        continue
                    seen_iids.add(iid_str)
                    commits = await self._fetch_mr_commits(pid, iid_str)
                    results.append(_parse_mr(raw, commit_messages=commits))
        return results

    async def get_related_issues_for_mr(self, mr_id: str) -> list[str]:
        sep = "!" if "!" in mr_id else (":" if ":" in mr_id else None)
        if sep is None:
            return []
        pid_str, iid = mr_id.split(sep, 1)
        if not pid_str.strip().isdigit():
            return []
        url = self._api_url(
            f"projects/{self._encode_project(int(pid_str))}/merge_requests/{iid}/closes_issues"
        )
        data = await self._get_json(url)
        keys: list[str] = []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    ref = str(item.get("references", {}).get("full") or item.get("title") or "")
                    for match in re.findall(r"\b[A-Z][A-Z0-9]+-\d+\b", ref):
                        if match not in keys:
                            keys.append(match)
        return keys

    async def aclose(self) -> None:
        await self._client.aclose()
