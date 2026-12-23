"""Local Streamable HTTP GitLab MCP bridge for LoanOps Compare (ADR-042 shim).

Why: official ``https://gitlab.pnmac.com/api/v4/mcp`` rejects legacy ``glpat`` PATs.
This process speaks Streamable HTTP (what External MCP expects) and calls the
normal GitLab REST API with ``GITLAB_PERSONAL_ACCESS_TOKEN`` / the inbound Bearer.

Env (loaded by start-stack from ``.env.secrets`` into the process):
  GITLAB_API_URL                 default https://gitlab.pnmac.com/api/v4
  GITLAB_PERSONAL_ACCESS_TOKEN   GitLab REST token (legacy PAT OK here)
  APP_TOKEN_GITLAB_MCP           Bearer LoanOps sends; must match REST token
                                 (or set GITLAB_MCP_BRIDGE_AUTH to that Bearer)
  GITLAB_MCP_BRIDGE_HOST         default 127.0.0.1
  GITLAB_MCP_BRIDGE_PORT         default 8010
  GITLAB_MCP_BRIDGE_PATH         default /mcp

Run:
  uv run python scripts/dev/gitlab_mcp_bridge.py
"""

from __future__ import annotations

import json
import os
import secrets
from typing import Any
from urllib.parse import quote

import httpx
import uvicorn
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from pydantic import AnyHttpUrl
def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _api_base() -> str:
    return _env("GITLAB_API_URL", "https://gitlab.pnmac.com/api/v4").rstrip("/")


def _gitlab_token() -> str:
    return _env("GITLAB_PERSONAL_ACCESS_TOKEN") or _env("APP_TOKEN_GITLAB_MCP")


def _bridge_auth_token() -> str:
    """Bearer LoanOps External MCP must present (CredentialBroker APP_TOKEN_GITLAB_MCP)."""
    return _env("GITLAB_MCP_BRIDGE_AUTH") or _env("APP_TOKEN_GITLAB_MCP") or _gitlab_token()


class _StaticBearerVerifier(TokenVerifier):
    def __init__(self, expected: str) -> None:
        self._expected = expected

    async def verify_token(self, token: str) -> AccessToken | None:
        if not self._expected or not token:
            return None
        if not secrets.compare_digest(token, self._expected):
            return None
        return AccessToken(token="accepted", client_id="gitlab-bridge", scopes=["mcp"])


async def _gl_get(path: str, params: dict[str, Any] | None = None) -> Any:
    token = _gitlab_token()
    if not token:
        raise RuntimeError(
            "GITLAB_PERSONAL_ACCESS_TOKEN (or APP_TOKEN_GITLAB_MCP) is not set"
        )
    url = f"{_api_base()}/{path.lstrip('/')}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            url,
            params=params or {},
            headers={"PRIVATE-TOKEN": token},
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"GitLab HTTP {resp.status_code}: {resp.text[:500]}")
    if not resp.content:
        return None
    return resp.json()


def _project_path(project_id: str) -> str:
    """Accept numeric id or URL-encoded path (group%2Fproject)."""
    raw = project_id.strip()
    if raw.isdigit():
        return raw
    return quote(raw, safe="")


def _dump(data: Any) -> str:
    return json.dumps(data, indent=2, default=str)


def create_app() -> Any:
    host = _env("GITLAB_MCP_BRIDGE_HOST", "127.0.0.1")
    port = int(_env("GITLAB_MCP_BRIDGE_PORT", "8010") or "8010")
    path = _env("GITLAB_MCP_BRIDGE_PATH", "/mcp") or "/mcp"
    if not path.startswith("/"):
        path = f"/{path}"
    auth_token = _bridge_auth_token()
    if not auth_token:
        raise RuntimeError(
            "Set APP_TOKEN_GITLAB_MCP or GITLAB_MCP_BRIDGE_AUTH for bridge Bearer auth"
        )
    if not _gitlab_token():
        raise RuntimeError("Set GITLAB_PERSONAL_ACCESS_TOKEN for GitLab REST calls")

    base = f"http://{host}:{port}"
    mcp = FastMCP(
        "LoanOpsGitLabBridge",
        instructions=(
            "Read-only GitLab REST bridge for LoanOps Compare. "
            "Uses legacy PAT against /api/v4 — not the official /api/v4/mcp server."
        ),
        host=host,
        port=port,
        streamable_http_path=path,
        stateless_http=True,
        json_response=True,
        token_verifier=_StaticBearerVerifier(auth_token),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(f"{base}/"),
            resource_server_url=AnyHttpUrl(f"{base}{path}"),
        ),
    )

    @mcp.tool()
    async def get_mcp_server_version() -> str:
        """Bridge version / identity."""
        return _dump(
            {
                "name": "loanops-gitlab-mcp-bridge",
                "mode": "rest_shim",
                "api": _api_base(),
            }
        )

    @mcp.tool()
    async def get_user() -> str:
        """Current authenticated GitLab user."""
        return _dump(await _gl_get("user"))

    @mcp.tool()
    async def get_project(project_id: str) -> str:
        """Get a project by id or path (e.g. group/project)."""
        return _dump(await _gl_get(f"projects/{_project_path(project_id)}"))

    @mcp.tool()
    async def list_projects(search: str = "", per_page: int = 20) -> str:
        """List projects visible to the token."""
        params: dict[str, Any] = {"membership": True, "per_page": min(per_page, 50)}
        if search.strip():
            params["search"] = search.strip()
        return _dump(await _gl_get("projects", params))

    @mcp.tool()
    async def get_merge_request(project_id: str, merge_request_iid: int) -> str:
        """Get one merge request by project + IID."""
        pid = _project_path(project_id)
        return _dump(
            await _gl_get(f"projects/{pid}/merge_requests/{int(merge_request_iid)}")
        )

    @mcp.tool()
    async def list_merge_requests(
        project_id: str,
        state: str = "opened",
        per_page: int = 20,
    ) -> str:
        """List merge requests for a project."""
        pid = _project_path(project_id)
        return _dump(
            await _gl_get(
                f"projects/{pid}/merge_requests",
                {"state": state, "per_page": min(per_page, 50)},
            )
        )

    @mcp.tool()
    async def get_merge_request_notes(project_id: str, merge_request_iid: int) -> str:
        """List notes on a merge request."""
        pid = _project_path(project_id)
        return _dump(
            await _gl_get(
                f"projects/{pid}/merge_requests/{int(merge_request_iid)}/notes",
                {"per_page": 50},
            )
        )

    @mcp.tool()
    async def get_merge_request_diffs(project_id: str, merge_request_iid: int) -> str:
        """List file diffs for a merge request (changes endpoint)."""
        pid = _project_path(project_id)
        return _dump(
            await _gl_get(
                f"projects/{pid}/merge_requests/{int(merge_request_iid)}/changes"
            )
        )

    @mcp.tool()
    async def get_merge_request_commits(project_id: str, merge_request_iid: int) -> str:
        """List commits on a merge request."""
        pid = _project_path(project_id)
        return _dump(
            await _gl_get(
                f"projects/{pid}/merge_requests/{int(merge_request_iid)}/commits"
            )
        )

    @mcp.tool()
    async def get_merge_request_pipelines(
        project_id: str, merge_request_iid: int
    ) -> str:
        """List pipelines for a merge request."""
        pid = _project_path(project_id)
        return _dump(
            await _gl_get(
                f"projects/{pid}/merge_requests/{int(merge_request_iid)}/pipelines"
            )
        )

    @mcp.tool()
    async def get_issue(project_id: str, issue_iid: int) -> str:
        """Get an issue by project + IID."""
        pid = _project_path(project_id)
        return _dump(await _gl_get(f"projects/{pid}/issues/{int(issue_iid)}"))

    @mcp.tool()
    async def list_pipelines(
        project_id: str,
        ref: str = "",
        per_page: int = 20,
    ) -> str:
        """List pipelines for a project."""
        pid = _project_path(project_id)
        params: dict[str, Any] = {"per_page": min(per_page, 50)}
        if ref.strip():
            params["ref"] = ref.strip()
        return _dump(await _gl_get(f"projects/{pid}/pipelines", params))

    @mcp.tool()
    async def get_pipeline(project_id: str, pipeline_id: int) -> str:
        """Get one pipeline."""
        pid = _project_path(project_id)
        return _dump(await _gl_get(f"projects/{pid}/pipelines/{int(pipeline_id)}"))

    @mcp.tool()
    async def get_job(project_id: str, job_id: int) -> str:
        """Get one CI job."""
        pid = _project_path(project_id)
        return _dump(await _gl_get(f"projects/{pid}/jobs/{int(job_id)}"))

    @mcp.tool()
    async def list_branches(project_id: str, search: str = "", per_page: int = 20) -> str:
        """List repository branches."""
        pid = _project_path(project_id)
        params: dict[str, Any] = {"per_page": min(per_page, 50)}
        if search.strip():
            params["search"] = search.strip()
        return _dump(await _gl_get(f"projects/{pid}/repository/branches", params))

    @mcp.tool()
    async def get_repository_file(
        project_id: str,
        file_path: str,
        ref: str = "HEAD",
    ) -> str:
        """Get a single file from the repository (metadata + content)."""
        pid = _project_path(project_id)
        encoded = quote(file_path.lstrip("/"), safe="")
        return _dump(
            await _gl_get(
                f"projects/{pid}/repository/files/{encoded}",
                {"ref": ref or "HEAD"},
            )
        )

    @mcp.tool()
    async def list_repository_tree(
        project_id: str,
        path: str = "",
        ref: str = "HEAD",
        per_page: int = 50,
    ) -> str:
        """List repository tree entries."""
        pid = _project_path(project_id)
        params: dict[str, Any] = {
            "ref": ref or "HEAD",
            "per_page": min(per_page, 100),
        }
        if path.strip():
            params["path"] = path.strip()
        return _dump(await _gl_get(f"projects/{pid}/repository/tree", params))

    @mcp.tool()
    async def get_commit(project_id: str, sha: str) -> str:
        """Get a commit by SHA."""
        pid = _project_path(project_id)
        return _dump(await _gl_get(f"projects/{pid}/repository/commits/{sha.strip()}"))

    @mcp.tool()
    async def list_commits(
        project_id: str,
        ref_name: str = "",
        per_page: int = 20,
    ) -> str:
        """List commits for a project."""
        pid = _project_path(project_id)
        params: dict[str, Any] = {"per_page": min(per_page, 50)}
        if ref_name.strip():
            params["ref_name"] = ref_name.strip()
        return _dump(await _gl_get(f"projects/{pid}/repository/commits", params))

    @mcp.tool()
    async def search(scope: str, search: str, per_page: int = 20) -> str:
        """GitLab search (scope: projects|issues|merge_requests|blobs|…)."""
        return _dump(
            await _gl_get(
                "search",
                {
                    "scope": scope.strip(),
                    "search": search.strip(),
                    "per_page": min(per_page, 50),
                },
            )
        )

    # Same shape as LoanOps MCP: streamable_http_app already binds streamable_http_path.
    return mcp.streamable_http_app()


def main() -> None:
    host = _env("GITLAB_MCP_BRIDGE_HOST", "127.0.0.1")
    port = int(_env("GITLAB_MCP_BRIDGE_PORT", "8010") or "8010")
    path = _env("GITLAB_MCP_BRIDGE_PATH", "/mcp") or "/mcp"
    print(f"GitLab MCP bridge http://{host}:{port}{path} (REST shim → {_api_base()})")
    uvicorn.run(create_app(), host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
