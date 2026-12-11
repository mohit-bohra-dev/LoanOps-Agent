"""Knowledge diff aggregation across new, updated, matched, and rejected buckets."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from packages.common.providers.graph_store import AbstractGraphStore
from packages.common.settings import Settings, get_settings
from packages.eakg.artifact_store import AbstractEakgArtifactStore, content_hash_payload
from packages.eakg.ingest.batches import get_batch
from packages.eakg.ingest.review import list_batch_review
from packages.eakg.semantic.release import get_release

DiffBucket = Literal["new", "updated", "matched", "rejected"]
DIFF_BUCKETS: tuple[DiffBucket, ...] = ("new", "updated", "matched", "rejected")


def classify_diff_bucket(
    *,
    has_reject_decision: bool,
    duplicate_suppressed: bool,
    newly_introduced: bool,
    hash_changed: bool,
) -> DiffBucket:
    """Assign an attributable review item to exactly one mutually exclusive bucket."""
    if has_reject_decision:
        return "rejected"
    if duplicate_suppressed:
        return "matched"
    if not newly_introduced:
        return "updated" if hash_changed else "matched"
    return "new"


def _parse_iso(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _is_before_batch(created_raw: object, batch_dt: datetime | None) -> bool:
    if batch_dt is None:
        return False
    created_dt = _parse_iso(created_raw)
    if created_dt is None:
        return False
    return created_dt < batch_dt.replace(microsecond=0)


def _evidence_pointers(item: Mapping[str, Any]) -> list[str]:
    pointers: list[str] = []
    for ref in item.get("evidence_refs") or []:
        rs = str(ref).strip()
        if rs and rs not in pointers:
            pointers.append(rs)
    for ev in item.get("evidence") or []:
        if not isinstance(ev, Mapping):
            continue
        cand = (
            ev.get("evidence_ref")
            or ev.get("locator")
            or ev.get("source_ref")
            or (
                f"{ev.get('repository_id', '')}:{ev.get('file_path', '')}:{ev.get('line_start', '')}"
                if ev.get("file_path")
                else None
            )
            or (
                f"sop:{ev.get('page_id')}#{ev.get('section_key', '')}"
                if ev.get("page_id")
                else None
            )
        )
        if cand:
            cs = str(cand).strip()
            if cs and cs not in pointers:
                pointers.append(cs)
    return pointers


def compute_diff_from_items(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Partition annotated review items into {new, updated, matched, rejected} with sub-totals."""
    buckets: dict[DiffBucket, list[dict[str, Any]]] = {b: [] for b in DIFF_BUCKETS}
    by_family: dict[str, dict[str, Any]] = {}

    for raw in items:
        bucket = classify_diff_bucket(
            has_reject_decision=bool(raw.get("has_reject_decision")),
            duplicate_suppressed=bool(raw.get("duplicate_suppressed")),
            newly_introduced=bool(raw.get("newly_introduced", True)),
            hash_changed=bool(raw.get("hash_changed")),
        )
        family = str(raw.get("family") or "unknown")
        item_type = str(raw.get("item_type") or "entity")
        is_rel = item_type == "relationship"

        row = {
            **dict(raw),
            "bucket": bucket,
            "evidence_pointers": _evidence_pointers(raw),
        }
        buckets[bucket].append(row)

        fam_entry = by_family.setdefault(
            family,
            {
                "total": 0,
                "entities": 0,
                "relationships": 0,
                "new": 0,
                "updated": 0,
                "matched": 0,
                "rejected": 0,
                "entities_by_bucket": {b: 0 for b in DIFF_BUCKETS},
                "relationships_by_bucket": {b: 0 for b in DIFF_BUCKETS},
            },
        )
        fam_entry["total"] += 1
        fam_entry[bucket] += 1
        if is_rel:
            fam_entry["relationships"] += 1
            fam_entry["relationships_by_bucket"][bucket] += 1
        else:
            fam_entry["entities"] += 1
            fam_entry["entities_by_bucket"][bucket] += 1

    totals = {
        "total": sum(len(v) for v in buckets.values()),
        "entities": sum(f["entities"] for f in by_family.values()),
        "relationships": sum(f["relationships"] for f in by_family.values()),
        "new": len(buckets["new"]),
        "updated": len(buckets["updated"]),
        "matched": len(buckets["matched"]),
        "rejected": len(buckets["rejected"]),
    }
    return {
        "buckets": buckets,
        "totals": totals,
        "by_family": by_family,
    }


def _semantic_release_baseline(
    arts: AbstractEakgArtifactStore,
    domain: str,
    version: str | None,
) -> dict[str, dict[str, Any]]:
    if not version:
        return {}
    rel = get_release(arts, domain, version)
    if not isinstance(rel, dict):
        return {}
    baseline: dict[str, dict[str, Any]] = {}

    def _consume(row: Any) -> None:
        if not isinstance(row, dict):
            return
        cid = str(row.get("candidate_id") or row.get("signature") or "").strip()
        if not cid:
            return
        ch = content_hash_payload(
            {
                "label": row.get("pref_label") or row.get("label") or "",
                "relation": row.get("relation"),
                "revision": row.get("revision") or 0,
            }
        )
        baseline[cid] = {
            "revision": row.get("revision") or 0,
            "content_hash": ch,
            "label": row.get("pref_label") or row.get("label") or "",
            "relation": row.get("relation"),
        }

    for c in rel.get("candidates") or []:
        _consume(c)
    layers = rel.get("layers")
    if isinstance(layers, dict):
        for rows in layers.values():
            if isinstance(rows, list):
                for c in rows:
                    _consume(c)
    return baseline


def _rejected_ids_from_decisions(arts: AbstractEakgArtifactStore) -> set[str]:
    rejected: set[str] = set()
    for d in arts.read_decisions():
        if not isinstance(d, dict):
            continue
        decision = str(d.get("decision") or "").strip().lower()
        action = str(d.get("action") or "").strip().lower()
        if decision == "rejected" or action == "reject":
            for key in ("proposal_id", "candidate_id", "relationship"):
                val = str(d.get(key) or "").strip()
                if val:
                    rejected.add(val)
                    if "/" in val:
                        rejected.add(val.rsplit("/", 1)[-1])
    return rejected


async def compute_batch_diff(
    arts: AbstractEakgArtifactStore,
    batch_id: str,
    *,
    graph_store: AbstractGraphStore | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Compute the batch-scoped knowledge diff anchored at batch start/release."""
    batch = get_batch(arts, batch_id)
    if batch is None:
        raise KeyError(f"unknown batch: {batch_id}")

    cfg = settings or get_settings()
    domain = str(batch.get("domain") or "escrow")
    active_sem_ver = batch.get("active_semantic_version")
    batch_created_dt = _parse_iso(batch.get("created_at"))

    items = await list_batch_review(arts, batch_id, graph_store=graph_store, settings=cfg)
    rejected_ids = _rejected_ids_from_decisions(arts)
    sem_baseline = _semantic_release_baseline(
        arts,
        domain,
        str(active_sem_ver) if active_sem_ver else None,
    )

    # Index pre-batch proposals by operation_key to detect updated vs matched EAKG proposals
    prior_by_op_key: dict[str, str] = {}
    for item in items:
        if item.get("family") != "capability":
            continue
        op_key = str((item.get("provenance") or {}).get("operation_key") or "")
        if op_key and _is_before_batch(item.get("created_at"), batch_created_dt):
            prior_by_op_key[op_key] = str(item.get("content_hash") or "")

    annotated: list[dict[str, Any]] = []
    for item in items:
        item_id = str(item.get("item_id") or "")
        family = str(item.get("family") or "")
        status = str(item.get("status") or "").strip().lower()

        has_reject = status == "rejected" or item_id in rejected_ids
        dup_suppressed = bool(item.get("duplicate_suppressed")) or status == "merged"

        newly_introduced = True
        hash_changed = False

        if family == "semantic":
            if item_id in sem_baseline:
                newly_introduced = False
                base = sem_baseline[item_id]
                raw_meta = item.get("metadata")
                meta: Mapping[str, Any] = raw_meta if isinstance(raw_meta, Mapping) else {}
                item_hash = content_hash_payload(
                    {
                        "label": item.get("label") or "",
                        "relation": meta.get("relation"),
                        "revision": item.get("revision") or 0,
                    }
                )
                hash_changed = (
                    item.get("revision") != base.get("revision")
                    or item_hash != base.get("content_hash")
                )
            else:
                newly_introduced = True
        elif family == "capability":
            op_key = str((item.get("provenance") or {}).get("operation_key") or "")
            if _is_before_batch(item.get("created_at"), batch_created_dt):
                newly_introduced = False
                hash_changed = False
            elif op_key and op_key in prior_by_op_key:
                newly_introduced = False
                hash_changed = str(item.get("content_hash") or "") != prior_by_op_key[op_key]
            else:
                newly_introduced = True

        annotated.append(
            {
                **item,
                "has_reject_decision": has_reject,
                "duplicate_suppressed": dup_suppressed,
                "newly_introduced": newly_introduced,
                "hash_changed": hash_changed,
            }
        )

    diff = compute_diff_from_items(annotated)
    return {
        "batch_id": batch_id,
        "domain": domain,
        "active_semantic_version": active_sem_ver,
        **diff,
    }
