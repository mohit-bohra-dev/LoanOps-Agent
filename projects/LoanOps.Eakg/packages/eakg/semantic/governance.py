"""Semantic governance: ownership, identity rules, history, drift (ADR-036 amend)."""

from __future__ import annotations

from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.semantic.state import DECISION_EVENT

# Non-human identities may never approve or publish.
REVIEWER_DENYLIST = frozenset(
    {"ai", "llm", "system", "pipeline", "anonymous", "bot", "agent"}
)

# Chat/AI proposers only — structural kg_extraction is not self-approval as "llm".
_AI_SOURCES = frozenset({"llm", "ai", "assist"})

GOVERNANCE_ACTIONS = frozenset({"approve", "reject", "merge", "modify", "deprecate", "publish"})


class GovernanceError(ValueError):
    """Raised when a governance rule blocks a decide/publish action."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(f"{code}: {detail}")


def _store(arts: AbstractEakgArtifactStore | None) -> AbstractEakgArtifactStore:
    return arts or get_eakg_artifact_store()


def governance_key(domain: str) -> str:
    return f"semantic.governance.{domain}"


def get_governance(
    domain: str, *, arts: AbstractEakgArtifactStore | None = None
) -> dict[str, Any] | None:
    raw = _store(arts).get_kv(governance_key(domain))
    return raw if isinstance(raw, dict) else None


def put_governance(
    domain: str,
    *,
    owners: dict[str, list[str]] | list[str],
    reviewers: list[str] | None = None,
    created_by: str,
    arts: AbstractEakgArtifactStore | None = None,
    style_guide: dict[str, Any] | None = None,
    strict_definitions: bool | None = None,
) -> dict[str, Any]:
    """Upsert domain governance. ``owners`` may be ``{"*": [...]}`` or a flat list."""
    store = _store(arts)
    if isinstance(owners, list):
        owner_map: dict[str, list[str]] = {"*": [str(o).strip() for o in owners if str(o).strip()]}
    else:
        owner_map = {
            str(k): [str(o).strip() for o in (v or []) if str(o).strip()]
            for k, v in owners.items()
        }
    if not any(owner_map.values()):
        raise GovernanceError("owners_required", "at least one owner required")
    for names in owner_map.values():
        for n in names:
            if n.lower() in REVIEWER_DENYLIST:
                raise GovernanceError("owner_denied", f"owner '{n}' is on denylist")
    prev = get_governance(domain, arts=store)
    now = utc_now_iso()
    record: dict[str, Any] = {
        "domain": domain,
        "owners": owner_map,
        "reviewers": [str(r).strip() for r in (reviewers or []) if str(r).strip()],
        "created_by": str(prev.get("created_by") if prev else created_by),
        "created_at": str(prev.get("created_at") if prev else now),
        "updated_at": now,
        "updated_by": created_by,
    }
    # Preserve optional policy fields unless explicitly overwritten.
    if style_guide is not None:
        record["style_guide"] = dict(style_guide)
    elif isinstance(prev, dict) and isinstance(prev.get("style_guide"), dict):
        record["style_guide"] = dict(prev["style_guide"])
    if strict_definitions is not None:
        record["strict_definitions"] = bool(strict_definitions)
    elif isinstance(prev, dict) and "strict_definitions" in prev:
        record["strict_definitions"] = bool(prev["strict_definitions"])
    store.put_kv(governance_key(domain), record)
    return record


def normalize_reviewer(reviewer: str | None) -> str:
    return str(reviewer or "").strip()


def is_denied_reviewer(reviewer: str) -> bool:
    return normalize_reviewer(reviewer).lower() in REVIEWER_DENYLIST


def owners_for(
    domain: str, *, layer: str = "*", arts: AbstractEakgArtifactStore | None = None
) -> list[str]:
    gov = get_governance(domain, arts=arts)
    if not gov:
        return []
    owners = gov.get("owners") or {}
    if not isinstance(owners, dict):
        return []
    specific = [str(o) for o in (owners.get(layer) or [])]
    star = [str(o) for o in (owners.get("*") or [])]
    # Deduplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for o in [*specific, *star]:
        key = o.lower()
        if key not in seen:
            seen.add(key)
            out.append(o)
    return out


def is_owner(
    domain: str,
    reviewer: str,
    *,
    layer: str = "*",
    arts: AbstractEakgArtifactStore | None = None,
) -> bool:
    name = normalize_reviewer(reviewer).lower()
    if not name:
        return False
    return name in {o.lower() for o in owners_for(domain, layer=layer, arts=arts)}


def proposed_by_of(candidate: dict[str, Any] | Any) -> str:
    """Resolve proposer identity from a candidate dict or SemanticCandidate."""
    if hasattr(candidate, "to_dict"):
        data = candidate.to_dict()
    elif isinstance(candidate, dict):
        data = candidate
    else:
        data = {}
    pb = str(data.get("proposed_by") or "").strip()
    if pb:
        return pb
    source = str(data.get("source") or "").strip().lower()
    if source in _AI_SOURCES:
        return "llm"
    return ""


def assert_decide_allowed(
    *,
    action: str,
    reviewer: str,
    candidate: dict[str, Any] | Any,
    domain: str,
    arts: AbstractEakgArtifactStore | None = None,
) -> None:
    """Raise GovernanceError when decide violates identity rules."""
    name = normalize_reviewer(reviewer)
    if action in {"approve", "reject", "merge", "modify", "deprecate", "split", "alt_label"}:
        if not name or is_denied_reviewer(name):
            raise GovernanceError(
                "reviewer_denied",
                f"reviewer '{reviewer or 'anonymous'}' may not {action}",
            )
    if action == "approve":
        proposer = proposed_by_of(candidate)
        if proposer and proposer.lower() == name.lower():
            raise GovernanceError(
                "self_approval",
                f"reviewer '{name}' may not approve their own proposal",
            )
        # LLM/AI-sourced candidates: any human may approve (not self).
        _ = domain
        _ = arts


def assert_publish_allowed(
    *,
    reviewer: str,
    domain: str,
    arts: AbstractEakgArtifactStore | None = None,
) -> dict[str, Any]:
    """Return governance status; raise when configured owners block publish."""
    name = normalize_reviewer(reviewer)
    if not name or is_denied_reviewer(name):
        raise GovernanceError(
            "reviewer_denied",
            f"reviewer '{reviewer or 'anonymous'}' may not publish",
        )
    gov = get_governance(domain, arts=arts)
    if gov is None:
        return {"governance": "unconfigured"}
    if not is_owner(domain, name, arts=arts):
        raise GovernanceError(
            "owner_required",
            f"'{name}' is not a domain owner for '{domain}'",
        )
    return {"governance": "ok", "owners": owners_for(domain, arts=arts)}


def candidate_history(
    candidate_id: str,
    *,
    domain: str | None = None,
    arts: AbstractEakgArtifactStore | None = None,
) -> list[dict[str, Any]]:
    store = _store(arts)
    events: list[dict[str, Any]] = []
    for row in store.read_decisions():
        if not isinstance(row, dict):
            continue
        if row.get("event") != DECISION_EVENT:
            continue
        if str(row.get("candidate_id") or "") != candidate_id:
            continue
        if domain and str(row.get("domain") or "") != domain:
            continue
        events.append(row)
    events.sort(key=lambda e: str(e.get("decided_at") or ""))
    return events


def domain_changelog(
    domain: str, *, arts: AbstractEakgArtifactStore | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    """Releases, rollbacks, deprecations, and publish pointers for a domain."""
    store = _store(arts)
    entries: list[dict[str, Any]] = []

    # Decision stream: deprecations + publishes recorded as decisions.
    for row in store.read_decisions():
        if not isinstance(row, dict):
            continue
        if str(row.get("domain") or "") != domain:
            continue
        action = str(row.get("action") or "")
        if action in {"deprecate", "publish", "rollback"} or row.get("event") in {
            "ontology.publish",
            "ontology.rollback",
            "semantic.publish",
            "semantic.rollback",
        }:
            entries.append(
                {
                    "kind": action or str(row.get("event") or "event"),
                    "at": row.get("decided_at") or row.get("at"),
                    "actor": row.get("reviewer") or row.get("published_by"),
                    "detail": row,
                }
            )

    # Active pointer + known releases via KV scan of common keys.
    active = store.get_kv(f"ontology.active.{domain}")
    if isinstance(active, dict):
        entries.append(
            {
                "kind": "active",
                "at": active.get("updated_at") or active.get("rolled_back_at"),
                "actor": active.get("rolled_back_by") or active.get("published_by"),
                "detail": active,
            }
        )

    # Enumerate release manifests by probing versions from decisions/active.
    versions: set[str] = set()
    if isinstance(active, dict) and active.get("version"):
        versions.add(str(active["version"]))
    for row in store.read_decisions():
        if isinstance(row, dict) and row.get("version") and str(row.get("domain")) == domain:
            versions.add(str(row["version"]))
    for ver in sorted(versions):
        rel = store.get_kv(f"ontology.release.{domain}.{ver}")
        if isinstance(rel, dict):
            entries.append(
                {
                    "kind": "release",
                    "at": rel.get("published_at"),
                    "actor": rel.get("published_by"),
                    "detail": {
                        "version": ver,
                        "change": rel.get("change"),
                        "pack_schema": rel.get("pack_schema"),
                        "published_by": rel.get("published_by"),
                    },
                }
            )

    # Drift summary snapshot if present.
    drift = detect_drift(domain, arts=store)
    if drift.get("drifted_pages"):
        entries.append(
            {
                "kind": "drift",
                "at": drift.get("checked_at"),
                "actor": "system",
                "detail": {
                    "drifted_pages": drift["drifted_pages"],
                    "count": len(drift["drifted_pages"]),
                },
            }
        )

    entries.sort(key=lambda e: str(e.get("at") or ""), reverse=True)
    return entries[:limit]


def detect_drift(
    domain: str, *, arts: AbstractEakgArtifactStore | None = None
) -> dict[str, Any]:
    """Compare crawl page versions with kg.page_versions / release evidence."""
    store = _store(arts)
    manifest = store.get_kv("docs.crawl_manifest") or {}
    pages = manifest.get("pages") if isinstance(manifest, dict) else {}
    if not isinstance(pages, dict):
        pages = {}
    page_versions = store.get_kv("kg.page_versions") or {}
    if not isinstance(page_versions, dict):
        page_versions = {}

    drifted: list[dict[str, Any]] = []
    for pid, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        current = str(entry.get("version") or "")
        prev = page_versions.get(str(pid))
        if not isinstance(prev, dict):
            continue
        if prev.get("version") and str(prev.get("version")) != current:
            drifted.append(
                {
                    "page_id": str(pid),
                    "title": entry.get("title"),
                    "crawl_version": current,
                    "kg_version": prev.get("version"),
                    "ontology_version": prev.get("ontology_version"),
                }
            )

    return {
        "domain": domain,
        "checked_at": utc_now_iso(),
        "drifted_pages": drifted,
        "count": len(drifted),
    }


def append_publish_event(
    domain: str,
    *,
    version: str,
    reviewer: str,
    arts: AbstractEakgArtifactStore | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    store = _store(arts)
    event: dict[str, Any] = {
        "event": "semantic.publish",
        "domain": domain,
        "action": "publish",
        "version": version,
        "reviewer": reviewer,
        "decided_at": utc_now_iso(),
    }
    if extra:
        event.update(extra)
    store.append_decision(event)
