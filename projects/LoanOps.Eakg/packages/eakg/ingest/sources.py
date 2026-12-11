"""Source reference registry and provider-backed validation (artifact-store KV)."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from packages.common.providers.factory import get_issue_tracker_provider, get_scm_provider
from packages.common.providers.issue_tracker import AbstractIssueTrackerProvider
from packages.common.providers.scm import AbstractScmProvider
from packages.common.settings import Settings, get_settings
from packages.eakg.artifact_store import AbstractEakgArtifactStore
from packages.eakg.registry import RepositoryRegistry
from packages.eakg.runtime import eakg_runtime
from pydantic import BaseModel, ConfigDict, field_validator

SourceKind = Literal["jira_issue", "gitlab_mr", "gitlab_repo", "doc_url"]
VALID_SOURCE_KINDS: frozenset[str] = frozenset(
    {"jira_issue", "gitlab_mr", "gitlab_repo", "doc_url"}
)

SOURCE_INDEX_KEY = "ingest.sources.index"
_JIRA_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*-\d+$")
_CONFLUENCE_PAGE_RE = re.compile(r"/pages/(\d+)")
_CONFLUENCE_SPACE_RE = re.compile(r"/spaces/([A-Za-z0-9_-]+)")
_GITLAB_MR_URL_RE = re.compile(r"/merge_requests/(\d+)")


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def source_kv_key(source_id: str) -> str:
    return f"ingest.sources.{source_id}"


class SourceCreatePayload(BaseModel):
    """PII-safe source creation payload: strictly typed kind + raw reference only."""

    model_config = ConfigDict(extra="forbid")

    kind: SourceKind
    reference: str

    @field_validator("reference")
    @classmethod
    def _validate_reference(cls, value: str, info: Any) -> str:
        ref = value.strip()
        if not ref:
            raise ValueError("reference must not be empty")
        if len(ref) > 512:
            raise ValueError("reference must be <= 512 characters")
        if any(ch.isspace() for ch in ref):
            raise ValueError("reference must not contain whitespace")
        kind = info.data.get("kind")
        if kind == "jira_issue" and not _JIRA_KEY_RE.fullmatch(ref):
            raise ValueError(f"malformed jira_issue reference: {ref}")
        if kind == "doc_url":
            parsed = urlparse(ref)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError(f"malformed doc_url reference: {ref}")
        return ref


def _load_source_index(arts: AbstractEakgArtifactStore) -> list[str]:
    raw = arts.get_kv(SOURCE_INDEX_KEY)
    if not isinstance(raw, dict):
        return []
    ids = raw.get("source_ids")
    if not isinstance(ids, list):
        return []
    return [str(s) for s in ids if str(s).strip()]


def _save_source_index(arts: AbstractEakgArtifactStore, source_ids: list[str]) -> None:
    deduped = list(dict.fromkeys(source_ids))
    arts.put_kv(SOURCE_INDEX_KEY, {"source_ids": deduped})


def create_source(
    arts: AbstractEakgArtifactStore,
    payload: dict[str, Any],
    *,
    created_by: str = "anonymous",
) -> dict[str, Any]:
    """Validate PII-safe payload and persist a source reference in KV store."""
    arts.ensure_schema()
    model = SourceCreatePayload.model_validate(payload)
    source_id = f"src_{uuid.uuid4().hex[:12]}"
    record: dict[str, Any] = {
        "source_id": source_id,
        "kind": model.kind,
        "reference": model.reference,
        "created_by": str(created_by or "anonymous").strip() or "anonymous",
        "created_at": _now_iso(),
        "resolved_target": None,
        "validation": None,
    }
    arts.put_kv(source_kv_key(source_id), record)
    ids = _load_source_index(arts)
    ids.append(source_id)
    _save_source_index(arts, ids)
    return record


def get_source(arts: AbstractEakgArtifactStore, source_id: str) -> dict[str, Any] | None:
    """Return a persisted, non-deleted source record or None."""
    row = arts.get_kv(source_kv_key(source_id))
    if not isinstance(row, dict) or row.get("deleted"):
        return None
    if source_id not in _load_source_index(arts):
        return None
    return row


def list_sources(arts: AbstractEakgArtifactStore) -> list[dict[str, Any]]:
    """Return all persisted source references in creation order."""
    out: list[dict[str, Any]] = []
    for sid in _load_source_index(arts):
        row = arts.get_kv(source_kv_key(sid))
        if isinstance(row, dict) and not row.get("deleted"):
            out.append(row)
    return out


def delete_source(arts: AbstractEakgArtifactStore, source_id: str) -> bool:
    """Remove a source reference from the index and mark tombstone."""
    ids = _load_source_index(arts)
    if source_id not in ids:
        return False
    remaining = [sid for sid in ids if sid != source_id]
    _save_source_index(arts, remaining)
    arts.put_kv(source_kv_key(source_id), {"source_id": source_id, "deleted": True})
    return True


def _normalize_repo_url(url: str) -> str:
    return url.strip().rstrip("/").removesuffix(".git").lower()


def _parse_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    out: dict[str, str] = {}
    for line in parts[1].splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _resolve_doc_url(
    arts: AbstractEakgArtifactStore,
    ref: str,
    cfg: Settings,
) -> str | None:
    """Resolve ``doc_url`` against crawl manifest or cached Confluence/docs data."""
    ref_norm = ref.strip().rstrip("/")
    page_match = _CONFLUENCE_PAGE_RE.search(ref_norm)
    target_page_id = page_match.group(1) if page_match else None
    space_match = _CONFLUENCE_SPACE_RE.search(ref_norm)
    target_space_key = space_match.group(1) if space_match else None

    manifest = arts.get_kv("docs.crawl_manifest") or {}
    raw_pages = manifest.get("pages")
    pages: dict[str, Any] = raw_pages if isinstance(raw_pages, dict) else {}
    for pid, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        source_url = str(entry.get("source_url") or "").strip().rstrip("/")
        if source_url and source_url == ref_norm:
            return str(pid)
        if target_page_id and str(pid) == target_page_id:
            return str(pid)
        if (
            target_space_key
            and not target_page_id
            and str(entry.get("space_key") or "").strip().lower() == target_space_key.lower()
        ):
            return f"space:{entry.get('space_key')}"

    cache_dir = Path(cfg.data.confluence.artifact_dir)
    if cache_dir.is_dir():
        for md_path in sorted(cache_dir.rglob("*.md")):
            try:
                fm = _parse_frontmatter(md_path.read_text(encoding="utf-8"))
            except OSError:
                continue
            s_url = str(fm.get("source_url") or "").strip().rstrip("/")
            pid_fm = str(fm.get("confluence_page_id") or "").strip()
            skey_fm = str(fm.get("space_key") or "").strip()
            if s_url and s_url == ref_norm:
                return pid_fm or md_path.stem
            if target_page_id and pid_fm == target_page_id:
                return pid_fm
            if target_space_key and not target_page_id and skey_fm.lower() == target_space_key.lower():
                return f"space:{skey_fm}"

    return None


async def validate_source(
    arts: AbstractEakgArtifactStore,
    source_id: str,
    *,
    issue_tracker: AbstractIssueTrackerProvider | None = None,
    scm: AbstractScmProvider | None = None,
    registry: RepositoryRegistry | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Validate a persisted source against its backing provider and record the outcome."""
    row = get_source(arts, source_id)
    if row is None:
        raise KeyError(f"unknown source: {source_id}")

    kind = str(row["kind"])
    ref = str(row["reference"])
    cfg = settings or get_settings()

    ok = False
    problem: str | None = None
    resolved_target: str | None = None

    try:
        if kind == "jira_issue":
            tracker = issue_tracker or get_issue_tracker_provider()
            issue = await tracker.get_issue(ref)
            if issue is not None:
                ok = True
                resolved_target = issue.key
            else:
                problem = f"jira_issue not found: {ref}"

        elif kind == "gitlab_mr":
            scm_client = scm or get_scm_provider()
            candidates = [ref]
            mr_url_m = _GITLAB_MR_URL_RE.search(ref)
            if mr_url_m:
                num = mr_url_m.group(1)
                candidates.extend([num, f"MR-{num}"])
            mr = None
            for cand in dict.fromkeys(candidates):
                mr = await scm_client.get_merge_request(cand)
                if mr is not None:
                    break
            if mr is not None:
                ok = True
                resolved_target = mr.id
            else:
                problem = f"gitlab_mr not found: {ref}"

        elif kind == "gitlab_repo":
            reg = registry
            if reg is None:
                reg, _store, _arts = eakg_runtime(cfg)
            rec = reg.get(ref)
            if rec is None:
                norm_ref = _normalize_repo_url(ref)
                for candidate in reg.list():
                    if candidate.git_url and _normalize_repo_url(candidate.git_url) == norm_ref:
                        rec = candidate
                        break
            if rec is not None:
                ok = True
                resolved_target = rec.repository_id
            else:
                problem = f"gitlab_repo not registered: {ref}"

        elif kind == "doc_url":
            resolved = _resolve_doc_url(arts, ref, cfg)
            if resolved is not None:
                ok = True
                resolved_target = resolved
            else:
                problem = f"doc_url not found in crawl manifest or docs data: {ref}"

        else:
            problem = f"unsupported source kind {kind}: {ref}"
    except Exception as exc:  # noqa: BLE001
        ok = False
        resolved_target = None
        problem = f"{kind} validation failed for {ref}: {str(exc)[:180]}"

    updated = {
        **row,
        "resolved_target": resolved_target,
        "validation": {
            "ok": ok,
            "problem": problem,
            "validated_at": _now_iso(),
        },
    }
    arts.put_kv(source_kv_key(source_id), updated)
    return updated
