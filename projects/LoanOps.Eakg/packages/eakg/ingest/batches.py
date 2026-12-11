"""Ingestion batch lifecycle, guarded run dispatch, and live ledger status derivation."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore
from packages.eakg.ingest.validate import first_blocking_reason, validate_batch
from packages.eakg.semantic.release import active_version

BATCH_INDEX_KEY = "ingest.batches.index"
_TERMINAL_RUN_STATUSES = frozenset({"succeeded", "partial", "failed"})


class BatchValidationError(RuntimeError):
    """Raised when batch execution is refused due to missing/failing validation."""


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def batch_kv_key(batch_id: str) -> str:
    return f"ingest.batches.{batch_id}"


def _load_batch_index(arts: AbstractEakgArtifactStore) -> list[str]:
    raw = arts.get_kv(BATCH_INDEX_KEY)
    if not isinstance(raw, dict):
        return []
    ids = raw.get("batch_ids")
    if not isinstance(ids, list):
        return []
    return [str(b) for b in ids if str(b).strip()]


def _save_batch_index(arts: AbstractEakgArtifactStore, batch_ids: list[str]) -> None:
    arts.put_kv(BATCH_INDEX_KEY, {"batch_ids": list(dict.fromkeys(batch_ids))})


def _log_tail(path: str | None, *, lines: int = 200) -> list[str]:
    if not path:
        return []
    p = Path(path)
    if not p.is_file():
        return []
    try:
        return p.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
    except OSError:
        return []


def derive_batch_status(run_statuses: Sequence[str]) -> str | None:
    """Derive terminal batch status from linked terminal run statuses.

    Returns ``None`` if ``run_statuses`` is empty or any run is non-terminal.
    """
    if not run_statuses:
        return None
    normalized = [str(s or "").strip().lower() for s in run_statuses]
    if any(s not in _TERMINAL_RUN_STATUSES for s in normalized):
        return None
    if all(s == "succeeded" for s in normalized):
        return "succeeded"
    if all(s == "failed" for s in normalized):
        return "failed"
    return "partial"


def create_batch(
    arts: AbstractEakgArtifactStore,
    *,
    domain: str,
    source_ids: Sequence[str],
    pipeline_ids: Sequence[str],
    params: Mapping[str, Any] | None = None,
    created_by: str = "anonymous",
) -> dict[str, Any]:
    """Persist a new draft ingestion batch capturing active semantic release version."""
    arts.ensure_schema()
    norm_domain = str(domain or "escrow").strip() or "escrow"
    clean_sources = list(dict.fromkeys(str(s).strip() for s in source_ids if str(s).strip()))
    clean_pipelines = list(dict.fromkeys(str(p).strip() for p in pipeline_ids if str(p).strip()))
    if not clean_sources:
        raise ValueError("at least one source_id is required")
    if not clean_pipelines:
        raise ValueError("at least one pipeline_id is required")

    batch_id = f"batch_{uuid.uuid4().hex[:12]}"
    sem_ver = active_version(arts, norm_domain)
    record: dict[str, Any] = {
        "batch_id": batch_id,
        "domain": norm_domain,
        "source_ids": clean_sources,
        "pipeline_ids": clean_pipelines,
        "params": dict(params or {}),
        "status": "draft",
        "run_ids": [],
        "created_by": str(created_by or "anonymous").strip() or "anonymous",
        "created_at": _now_iso(),
        "started_at": None,
        "finished_at": None,
        "active_semantic_version": sem_ver,
        "validation_report": None,
    }
    arts.put_kv(batch_kv_key(batch_id), record)
    ids = _load_batch_index(arts)
    ids.append(batch_id)
    _save_batch_index(arts, ids)
    return record


def get_batch_raw(arts: AbstractEakgArtifactStore, batch_id: str) -> dict[str, Any] | None:
    row = arts.get_kv(batch_kv_key(batch_id))
    return row if isinstance(row, dict) else None


def validate_and_store_batch(
    arts: AbstractEakgArtifactStore,
    batch_id: str,
    *,
    pipeline_specs: Mapping[str, Mapping[str, Any]] | None = None,
    layer_has_approved: Callable[[str, str], bool] | None = None,
) -> dict[str, Any]:
    """Compute validation report, store it on the batch, and return the report."""
    batch = get_batch_raw(arts, batch_id)
    if batch is None:
        raise KeyError(f"unknown batch: {batch_id}")

    report = validate_batch(
        arts,
        domain=str(batch.get("domain") or "escrow"),
        source_ids=list(batch.get("source_ids") or []),
        pipeline_ids=list(batch.get("pipeline_ids") or []),
        params=dict(batch.get("params") or {}),
        pipeline_specs=pipeline_specs,
        layer_has_approved=layer_has_approved,
    )
    updated = dict(batch)
    updated["validation_report"] = report
    if updated.get("status") in {"draft", "validated"}:
        updated["status"] = "validated" if report["executable"] else "draft"
    arts.put_kv(batch_kv_key(batch_id), updated)
    return report


def _build_pipeline_params(
    pipeline_id: str,
    batch: Mapping[str, Any],
    report: Mapping[str, Any],
) -> dict[str, Any]:
    derived = dict(report.get("params") or {})
    overrides = dict(batch.get("params") or {})
    merged: dict[str, Any] = {
        **derived,
        **overrides,
        "domain": str(batch.get("domain") or "escrow"),
    }

    if pipeline_id in {"code_to_engineering_kg", "code_to_eakg"}:
        if not merged.get("repository_id"):
            rids = merged.get("repository_ids")
            if isinstance(rids, list) and rids:
                merged["repository_id"] = str(rids[0])
    elif pipeline_id == "past_experience_ingest":
        keys = merged.get("issue_keys")
        if isinstance(keys, list) and len(keys) == 0:
            merged["issue_keys"] = None
            if "include_unlinked_mrs" not in overrides:
                merged["include_unlinked_mrs"] = True
    elif pipeline_id == "process_extraction":
        pids = merged.get("page_ids")
        if isinstance(pids, list) and len(pids) == 0:
            merged["page_ids"] = None
    elif pipeline_id in {"capability_proposals", "relationship_discovery"}:
        rids = merged.get("repository_ids")
        if isinstance(rids, list) and len(rids) == 0:
            merged["repository_ids"] = None

    return merged


def start_batch(
    arts: AbstractEakgArtifactStore,
    batch_id: str,
    *,
    create_run_fn: Callable[..., str],
    dispatch_fn: Callable[[str], None],
    triggered_by: str = "anonymous",
) -> dict[str, Any]:
    """Refuse unvalidated/non-executable batches, then create and dispatch one run per pipeline."""
    batch = get_batch_raw(arts, batch_id)
    if batch is None:
        raise KeyError(f"unknown batch: {batch_id}")

    if batch.get("status") in {"running", "succeeded", "partial", "failed"} or batch.get("run_ids"):
        raise BatchValidationError(f"batch {batch_id} has already been started")

    report = batch.get("validation_report")
    if not isinstance(report, dict):
        raise BatchValidationError(
            f"batch {batch_id} has no stored validation report; validate before starting"
        )
    if not report.get("executable"):
        raise BatchValidationError(first_blocking_reason(report))

    created_run_ids: list[str] = []
    for pid in list(batch.get("pipeline_ids") or []):
        run_params = _build_pipeline_params(pid, batch, report)
        run_id = create_run_fn(pid, run_params, triggered_by=triggered_by)
        created_run_ids.append(run_id)

    for run_id in created_run_ids:
        dispatch_fn(run_id)

    updated = {
        **batch,
        "status": "running",
        "run_ids": created_run_ids,
        "started_at": _now_iso(),
    }
    arts.put_kv(batch_kv_key(batch_id), updated)
    return get_batch(arts, batch_id) or updated


def _hydrate_runs(arts: AbstractEakgArtifactStore, run_ids: Sequence[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for rid in run_ids:
        row = arts.get_pipeline_run(rid)
        if row is None:
            rows.append(
                {
                    "run_id": rid,
                    "pipeline_id": "unknown",
                    "status": "unknown",
                    "error": "run missing from ledger",
                    "logs": [],
                }
            )
            continue
        hydrated = dict(row)
        hydrated["logs"] = _log_tail(str(row.get("log_path") or "") or None)
        rows.append(hydrated)
    return rows


def get_batch(arts: AbstractEakgArtifactStore, batch_id: str) -> dict[str, Any] | None:
    """Load batch, refresh derived terminal status from ledger rows, and embed live runs."""
    batch = get_batch_raw(arts, batch_id)
    if batch is None:
        return None
    run_ids = [str(r) for r in (batch.get("run_ids") or [])]
    runs = _hydrate_runs(arts, run_ids)

    if batch.get("status") == "running" and run_ids:
        derived = derive_batch_status([str(r.get("status") or "") for r in runs])
        if derived is not None:
            batch = {
                **batch,
                "status": derived,
                "finished_at": batch.get("finished_at") or _now_iso(),
            }
            arts.put_kv(batch_kv_key(batch_id), batch)

    return {**batch, "runs": runs}


def list_batches(
    arts: AbstractEakgArtifactStore,
    *,
    domain: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List batches newest-first with refreshed status and optional domain/status filters."""
    out: list[dict[str, Any]] = []
    for bid in reversed(_load_batch_index(arts)):
        row = get_batch(arts, bid)
        if row is None:
            continue
        if domain and str(row.get("domain") or "") != domain:
            continue
        if status and str(row.get("status") or "") != status:
            continue
        out.append(row)
    return out
