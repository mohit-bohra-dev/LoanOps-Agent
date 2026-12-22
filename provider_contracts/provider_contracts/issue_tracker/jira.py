"""Live read-only Jira issue tracker provider.

Uses the Jira REST API v3 (Cloud) / v2 (Server/Data Center) over HTTPS.
Only GET requests and JQL searches are issued — no POST/PUT/DELETE writes.

PII policy: author display names and email addresses are NEVER stored.
Comments use a synthetic role handle derived from the account id suffix.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from ._base import (
    RESOLVED_STATUSES,
    AbstractIssueTrackerProvider,
    IssueComment,
    IssueRecord,
    IssueRemoteLink,
    IssueTrackerError,
    IssueTrackerUnavailable,
)

# ---------------------------------------------------------------------------
# Helpers — PII sanitisation
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"[^a-zA-Z0-9]+")
_JIRA_KEY_RE = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")


def _validate_issue_key(key: str) -> str:
    norm = key.strip().upper()
    if not _JIRA_KEY_RE.match(norm):
        raise IssueTrackerError(f"Invalid Jira issue key format: {key!r}")
    return norm


def _role_handle(account_id: str | None) -> str:
    """Return a deterministic, PII-free role handle from a Jira account id.

    E.g.  "5b10a2844c20165700ffe9ac" → "eng-fe9ac"
    """
    if not account_id:
        return "eng-unknown"
    # Take up to 5 trailing hex-ish chars — no name, no email.
    tail = re.sub(r"[^a-zA-Z0-9]", "", account_id)[-5:] or "anon"
    return f"eng-{tail}"


# ---------------------------------------------------------------------------
# Field extraction helpers
# ---------------------------------------------------------------------------

def _str_field(fields: dict[str, Any], key: str) -> str:
    val = fields.get(key)
    if isinstance(val, str):
        return val
    if isinstance(val, dict):
        # Jira often returns {"name": "..."} or {"value": "..."}
        return str(val.get("name") or val.get("value") or "")
    return ""


def _build_jql(
    project_keys: list[str],
    extra_query: str | None,
    resolved: bool,
) -> str:
    parts: list[str] = []
    if project_keys:
        keys_csv = ", ".join(f'"{k}"' for k in project_keys)
        parts.append(f"project in ({keys_csv})")
    if resolved:
        parts.append('statusCategory = Done')
    if extra_query:
        parts.append(f"text ~ {extra_query!r}")
    return " AND ".join(parts) if parts else "order by created DESC"


def _parse_comment(raw: dict[str, Any]) -> IssueComment:
    author = raw.get("author") or {}
    account_id: str | None = author.get("accountId") or author.get("key") or None
    created = raw.get("created") or ""
    body_obj = raw.get("body")
    if isinstance(body_obj, str):
        body_text = body_obj
    elif isinstance(body_obj, dict):
        # Jira v3 ADF format — extract plain text from paragraphs
        body_text = _extract_adf_text(body_obj)
    else:
        body_text = ""
    return IssueComment(
        id=str(raw.get("id", "")),
        author_role=_role_handle(account_id),
        body=body_text,
        created_at=str(created),
    )


def _extract_adf_text(node: dict[str, Any]) -> str:
    """Flatten an Atlassian Document Format node to plain text."""
    if node.get("type") == "text":
        return str(node.get("text", ""))
    parts: list[str] = []
    for child in node.get("content") or []:
        parts.append(_extract_adf_text(child))
    return " ".join(p for p in parts if p)


def _description_text(desc: Any) -> str:
    if desc is None:
        return ""
    if isinstance(desc, str):
        return desc
    if isinstance(desc, dict):
        return _extract_adf_text(desc)
    return ""


def _parse_issue(raw: dict[str, Any]) -> IssueRecord:
    fields: dict[str, Any] = raw.get("fields") or {}
    key = str(raw.get("key", ""))
    status_name = _str_field(fields.get("status") or {}, "name").lower()
    resolution_name: str | None = None
    res_obj = fields.get("resolution")
    if isinstance(res_obj, dict):
        resolution_name = str(res_obj.get("name") or "")
    elif isinstance(res_obj, str):
        resolution_name = res_obj

    resolved_at: str | None = fields.get("resolutiondate") or None

    comment_data: list[dict[str, Any]] = []
    comment_obj = fields.get("comment")
    if isinstance(comment_obj, dict):
        comment_data = comment_obj.get("comments") or []
    elif isinstance(comment_obj, list):
        comment_data = comment_obj

    comments = tuple(_parse_comment(c) for c in comment_data)

    # linked_keys from issuelinks
    linked_keys: list[str] = []
    for link in fields.get("issuelinks") or []:
        if isinstance(link, dict):
            for dir_key in ("inwardIssue", "outwardIssue"):
                linked_issue = link.get(dir_key)
                if isinstance(linked_issue, dict) and linked_issue.get("key"):
                    linked_keys.append(str(linked_issue["key"]))

    # app_hint: derive from components or labels
    app_hint: str | None = None
    components = fields.get("components") or []
    if components and isinstance(components, list):
        first_comp = components[0]
        if isinstance(first_comp, dict):
            app_hint = str(first_comp.get("name") or "")
    if not app_hint:
        labels = fields.get("labels") or []
        if labels:
            app_hint = str(labels[0])

    # environment: custom field or environment text field
    env_val = fields.get("environment") or fields.get("customfield_10000")
    environment: str | None = None
    if isinstance(env_val, str) and env_val.strip():
        environment = env_val.strip()

    return IssueRecord(
        key=key,
        summary=str(fields.get("summary") or ""),
        description=_description_text(fields.get("description")),
        status=status_name,
        resolution=resolution_name,
        app_hint=app_hint or None,
        environment=environment,
        resolved_at=resolved_at,
        comments=comments,
        linked_keys=tuple(linked_keys),
    )


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------

class JiraIssueTrackerProvider(AbstractIssueTrackerProvider):
    """Read-only Jira REST API provider.

    Supports:
    - Bearer token (PAT / Jira Cloud API token passed as bearer)
    - HTTP Basic auth (username + API token)

    Auth is injected at construction time — never logged.
    All HTTP calls are GET-only (JQL search uses GET with query params).
    """

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        project_keys: list[str] | None = None,
        auth_mode: str = "bearer",          # "bearer" | "basic"
        username: str = "",                 # only for basic auth
        timeout_seconds: float = 30.0,
        api_version: str = "3",             # "2" for Server/DC, "3" for Cloud
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._project_keys: list[str] = list(project_keys or [])
        self._timeout = timeout_seconds
        self._api_version = api_version.strip()

        auth: httpx.Auth | None = None
        headers: dict[str, str] = {"Accept": "application/json"}
        if auth_mode == "basic":
            auth = httpx.BasicAuth(username=username, password=token)
        else:
            headers["Authorization"] = f"Bearer {token}"

        client_kwargs: dict[str, Any] = {
            "headers": headers,
            "timeout": httpx.Timeout(timeout_seconds),
            "follow_redirects": True,
        }
        if auth is not None:
            client_kwargs["auth"] = auth
        if transport is not None:
            client_kwargs["transport"] = transport

        self._client = httpx.AsyncClient(**client_kwargs)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _api_url(self, path: str) -> str:
        return f"{self._base}/rest/api/{self._api_version}/{path.lstrip('/')}"

    async def _get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        try:
            resp = await self._client.get(url, params=params)
        except httpx.TimeoutException as exc:
            raise IssueTrackerUnavailable(f"Jira request timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise IssueTrackerUnavailable(f"Jira network error: {exc}") from exc
        except httpx.HTTPError as exc:
            raise IssueTrackerError(f"Jira HTTP error: {exc}") from exc

        if resp.status_code == 401:
            raise IssueTrackerError("Jira authentication failed (401)")
        if resp.status_code == 403:
            raise IssueTrackerError("Jira authorisation denied (403)")
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise IssueTrackerError(
                f"Jira returned HTTP {resp.status_code}: {resp.text[:200]}"
            )
        return resp.json()

    # ------------------------------------------------------------------
    # AbstractIssueTrackerProvider
    # ------------------------------------------------------------------

    async def search_issues(
        self,
        query: str | None = None,
        *,
        statuses: frozenset[str] | None = None,
        limit: int = 50,
    ) -> list[IssueRecord]:
        """Search for issues via JQL (read-only GET) with optional status filter."""
        resolved_only = statuses is not None and {
            s.strip().lower() for s in statuses
        }.issubset(RESOLVED_STATUSES)
        jql = _build_jql(
            project_keys=self._project_keys,
            extra_query=query,
            resolved=resolved_only,
        )
        fields = (
            "summary,description,status,resolution,resolutiondate,"
            "comment,issuelinks,components,labels,environment,customfield_10000"
        )
        params: dict[str, Any] = {
            "jql": jql,
            "maxResults": min(limit, 100),
            "fields": fields,
        }
        # Cloud removed /rest/api/3/search (HTTP 410) — use enhanced search/jql.
        url = self._api_url("search/jql")
        data = await self._get_json(url, params=params)
        if not isinstance(data, dict):
            return []
        issues_raw: list[dict[str, Any]] = data.get("issues") or []
        records: list[IssueRecord] = []
        allowed = {s.strip().lower() for s in statuses} if statuses is not None else None
        for raw in issues_raw:
            record = _parse_issue(raw)
            if allowed is not None:
                if resolved_only:
                    if not (record.status.lower() in allowed or record.resolution):
                        continue
                elif record.status.lower() not in allowed:
                    continue
            records.append(record)
        return records[:limit]

    async def search_resolved_issues(
        self,
        query: str | None = None,
        *,
        limit: int = 50,
    ) -> list[IssueRecord]:
        """Search for resolved issues via JQL (read-only GET)."""
        return await self.search_issues(query, statuses=RESOLVED_STATUSES, limit=limit)

    async def get_issue(self, key: str) -> IssueRecord | None:
        """Fetch a single issue by key (GET /rest/api/{v}/issue/{key})."""
        norm = _validate_issue_key(key)
        url = self._api_url(f"issue/{norm}")
        fields = (
            "summary,description,status,resolution,resolutiondate,"
            "comment,issuelinks,components,labels,environment,customfield_10000"
        )
        data = await self._get_json(url, params={"fields": fields})
        if data is None:
            return None
        return _parse_issue(data)

    async def get_remote_links(self, issue_key: str) -> list[IssueRemoteLink]:
        """Fetch documented remote links (GET /rest/api/{v}/issue/{key}/remotelink)."""
        norm = _validate_issue_key(issue_key)
        url = self._api_url(f"issue/{norm}/remotelink")
        data = await self._get_json(url)
        if not isinstance(data, list):
            return []
        links: list[IssueRemoteLink] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            raw_obj = item.get("object")
            obj: dict[str, Any] = raw_obj if isinstance(raw_obj, dict) else {}
            raw_app = item.get("application")
            app: dict[str, Any] = raw_app if isinstance(raw_app, dict) else {}
            url_val = str(obj.get("url") or item.get("url") or "")
            if not url_val:
                continue
            links.append(
                IssueRemoteLink(
                    id=str(item.get("id", "")),
                    url=url_val,
                    title=str(obj.get("title") or item.get("title") or ""),
                    relationship=str(item.get("relationship") or ""),
                    application_name=str(app.get("name") or ""),
                )
            )
        return links

    async def aclose(self) -> None:
        await self._client.aclose()
