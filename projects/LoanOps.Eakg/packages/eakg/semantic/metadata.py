"""Metadata schema discovery from crawl manifests (ADR-036 Stage 2)."""

from __future__ import annotations

import re
from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.semantic.confidence import score_confidence
from packages.eakg.semantic.release import approved_layer_rows, register_domain
from packages.eakg.semantic.state import (
    fold_candidates,
    normalize_label,
    semantic_repository_id,
    signature,
)

# Canonical field catalog — never invent values; only propose schema presence.
_CANONICAL_FIELDS: list[dict[str, str]] = [
    {"name": "page_id", "type": "string", "role": "document_id"},
    {"name": "title", "type": "string", "role": "title"},
    {"name": "space_key", "type": "string", "role": "business_domain"},
    {"name": "version", "type": "string", "role": "version"},
    {"name": "source_url", "type": "string", "role": "source"},
    {"name": "parent_id", "type": "string", "role": "process"},
    {"name": "owner_id", "type": "string", "role": "owner"},
    {"name": "author_id", "type": "string", "role": "owner"},
    {"name": "owner", "type": "string", "role": "owner"},
    {"name": "status", "type": "string", "role": "lifecycle_status"},
    {"name": "created_at", "type": "datetime", "role": "effective_date"},
    {"name": "modified_at", "type": "datetime", "role": "version"},
    {"name": "labels", "type": "string[]", "role": "document_type"},
    {"name": "effective_date", "type": "date", "role": "effective_date"},
    {"name": "expiration_date", "type": "date", "role": "expiration_date"},
]

_SECTION_FIELDS: list[dict[str, str]] = [
    {"name": "section_key", "type": "string", "role": "section_id"},
    {"name": "heading_level", "type": "integer", "role": "structure"},
    {"name": "parent_section", "type": "string", "role": "structure"},
    {"name": "page_version", "type": "string", "role": "version"},
    {"name": "section_status", "type": "string", "role": "lifecycle_status"},
]


def canonical_metadata_fields() -> list[dict[str, str]]:
    """Public read-only view of the canonical + section field catalog."""
    return [*_CANONICAL_FIELDS, *_SECTION_FIELDS]


_STATUS_DRAFT = re.compile(r"\b(draft|wip|work[- ]in[- ]progress)\b", re.I)
_STATUS_RETIRED = re.compile(r"\b(retired|obsolete|archived|deprecated|superseded)\b", re.I)
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def _field_present(entry: dict[str, Any], name: str) -> bool:
    meta = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    if name in entry and entry.get(name) not in (None, "", []):
        return True
    if name in meta and meta.get(name) not in (None, "", []):
        return True
    return False


def normalize_status(entry: dict[str, Any]) -> str:
    """Map labels/title markers → draft | active | retired."""
    meta = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    raw = str(entry.get("status") or meta.get("status") or "").strip().lower()
    if raw in {"draft", "active", "retired"}:
        return raw
    blob_parts = [
        str(entry.get("title") or ""),
        " ".join(str(x) for x in (entry.get("labels") or meta.get("labels") or [])),
        raw,
    ]
    blob = " ".join(blob_parts)
    if _STATUS_RETIRED.search(blob):
        return "retired"
    if _STATUS_DRAFT.search(blob):
        return "draft"
    return "active"


def normalize_owner(entry: dict[str, Any]) -> str:
    meta = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    for key in ("owner", "owner_id", "author_id"):
        val = entry.get(key) or meta.get(key)
        if val not in (None, "", []):
            return str(val)
    return ""


def _section_records(page_id: str, body: str, page_version: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    stack: list[tuple[int, str]] = []  # (level, section_key)
    lines = body.splitlines()
    current_title = "_preamble"
    current_level = 0
    buf: list[str] = []

    def _flush() -> None:
        nonlocal current_title, current_level
        text = "\n".join(buf).strip()
        if not text and current_title == "_preamble":
            return
        slug = normalize_label(current_title).replace(" ", "-") or "preamble"
        key = f"{page_id}#{slug}"
        parent = ""
        while stack and stack[-1][0] >= current_level:
            stack.pop()
        if stack:
            parent = stack[-1][1]
        status = "active"
        if _STATUS_RETIRED.search(current_title):
            status = "retired"
        elif _STATUS_DRAFT.search(current_title):
            status = "draft"
        records.append(
            {
                "section_key": key,
                "heading_level": current_level or 1,
                "parent_section": parent,
                "page_version": page_version,
                "section_status": status,
                "title": current_title,
            }
        )
        if current_level:
            stack.append((current_level, key))

    for line in lines:
        m = _HEADING.match(line.strip())
        if m:
            _flush()
            buf = []
            current_level = len(m.group(1))
            current_title = m.group(2).strip()
        else:
            buf.append(line)
    _flush()
    return records


async def run_metadata_schema_discovery(params: dict[str, Any]) -> dict[str, Any]:
    domain = str(params.get("domain") or "").strip()
    if not domain:
        return {"status": "failed", "error": "domain required", "candidates_written": 0}
    dry_run = bool(params.get("dry_run") or False)
    arts: AbstractEakgArtifactStore = params.get("_arts") or get_eakg_artifact_store()
    arts.ensure_schema()

    manifest = arts.get_kv("docs.crawl_manifest")
    pages = manifest.get("pages") if isinstance(manifest, dict) else None
    if not isinstance(pages, dict) or not pages:
        return {
            "status": "failed",
            "error": "no_crawl_manifest",
            "candidates_written": 0,
        }

    n_pages = len(pages)
    coverage: dict[str, int] = {f["name"]: 0 for f in _CANONICAL_FIELDS}
    status_counts = {"draft": 0, "active": 0, "retired": 0}
    section_coverage: dict[str, int] = {f["name"]: 0 for f in _SECTION_FIELDS}
    section_total = 0
    normalized_pages: list[dict[str, Any]] = []

    for pid, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        # Inject normalized owner/status onto a working copy for coverage.
        work = dict(entry)
        work["status"] = normalize_status(entry)
        work["owner"] = normalize_owner(entry)
        status_counts[work["status"]] = status_counts.get(work["status"], 0) + 1
        normalized_pages.append(work)
        for f in _CANONICAL_FIELDS:
            if _field_present(work, f["name"]):
                coverage[f["name"]] += 1

        path = str(entry.get("path") or "")
        body = arts.get_sop_page(path) if path else None
        if not body:
            continue
        for sec in _section_records(str(pid), body, str(entry.get("version") or "")):
            section_total += 1
            for f in _SECTION_FIELDS:
                if sec.get(f["name"]) not in (None, "", []):
                    section_coverage[f["name"]] += 1

    if dry_run:
        return {
            "status": "ok",
            "dry_run": True,
            "layer": "metadata_schema",
            "pages": n_pages,
            "coverage": coverage,
            "section_coverage": section_coverage,
            "section_total": section_total,
            "status_counts": status_counts,
            "candidates_written": 0,
        }

    vocab = approved_layer_rows(arts, domain, "vocabulary")
    vocab_labels = {
        normalize_label(str(v.get("pref_label") or v.get("label") or "")) for v in vocab
    }

    repo_id = semantic_repository_id(domain, "metadata_schema")
    existing = fold_candidates(
        arts.read_proposals(repo_id),
        arts.read_decisions(),
        domain=domain,
        layer="metadata_schema",
    )
    written = 0
    now = utc_now_iso()

    def _write_field(field: dict[str, str], present: int, total: int, *, kind_prefix: str) -> None:
        nonlocal written
        name = field["name"]
        kind = f"{kind_prefix}_field" if present > 0 else f"{kind_prefix}_gap"
        if kind_prefix == "metadata":
            kind = "metadata_field" if present > 0 else "metadata_gap"
        label = f"{name} ({field['type']})"
        sig = signature(domain, kind, label, layer="metadata_schema")
        if sig in existing and existing[sig].status == "rejected":
            return
        allowed: list[str] = []
        if name == "labels" and vocab_labels:
            allowed = sorted(vocab_labels)[:50]
        if name in {"status", "section_status"}:
            allowed = ["draft", "active", "retired"]
        cand = {
            "candidate_id": sig,
            "domain": domain,
            "layer": "metadata_schema",
            "kind": kind if kind in {"metadata_field", "metadata_gap"} else "metadata_field",
            "label": label,
            "pref_label": name,
            "normalized_label": normalize_label(label),
            "signature": sig,
            "status": "proposed",
            "source": "structural",
            "definition": (
                f"Field '{name}' present on {present}/{total}. "
                f"Role={field['role']}. Type={field['type']}."
            ),
            "confidence": score_confidence(
                source="structural",
                evidence=[{"page_id": "manifest", "quote": name}],
                grounded=True,
            ),
            "relation": {
                "field": name,
                "type": field["type"],
                "role": field["role"],
                "coverage": present,
                "pages": total,
                "allowed_values": allowed,
                "scope": kind_prefix,
            },
            "evidence": [
                {
                    "page_id": "manifest",
                    "section_key": "docs.crawl_manifest",
                    "quote": f"{name} coverage {present}/{total}",
                }
            ],
            "created_at": now,
            "updated_at": now,
        }
        arts.append_proposal(repo_id, cand)
        written += 1

    for field in _CANONICAL_FIELDS:
        _write_field(field, coverage[field["name"]], n_pages, kind_prefix="metadata")
    for field in _SECTION_FIELDS:
        _write_field(
            field,
            section_coverage[field["name"]],
            max(section_total, 1),
            kind_prefix="section",
        )

    # Persist normalized status/owner snapshot for downstream consumers.
    arts.put_kv(
        f"semantic.metadata.normalized.{domain}",
        {
            "domain": domain,
            "updated_at": now,
            "status_counts": status_counts,
            "pages": [
                {
                    "page_id": str(p.get("page_id") or p.get("path") or ""),
                    "status": p.get("status"),
                    "owner": p.get("owner"),
                    "version": p.get("version"),
                }
                for p in normalized_pages
            ],
            "section_total": section_total,
        },
    )

    register_domain(arts, domain)
    return {
        "status": "ok",
        "dry_run": False,
        "layer": "metadata_schema",
        "domain": domain,
        "pages": n_pages,
        "coverage": coverage,
        "section_coverage": section_coverage,
        "section_total": section_total,
        "status_counts": status_counts,
        "candidates_written": written,
    }
