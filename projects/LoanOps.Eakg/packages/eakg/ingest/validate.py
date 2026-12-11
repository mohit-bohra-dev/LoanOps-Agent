"""Batch compatibility validation, approved-layer gates, busy-pipeline gates, and param derivation."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore
from packages.eakg.ingest.sources import VALID_SOURCE_KINDS, get_source
from packages.eakg.semantic.release import approved_layer_rows

# Closed compatibility matrix (design.md): pipeline_id -> supported source kinds.
COMPATIBILITY_MATRIX: dict[str, tuple[str, ...]] = {
    "past_experience_ingest": ("jira_issue", "gitlab_mr"),
    "code_to_engineering_kg": ("gitlab_repo",),
    "capability_proposals": ("gitlab_repo",),
    "relationship_discovery": ("gitlab_repo",),
    "process_extraction": ("doc_url",),
    "semantic_vocabulary": ("doc_url",),
}

DEFAULT_REQUIRED_LAYERS: dict[str, tuple[str, ...]] = {
    "semantic_taxonomy": ("vocabulary",),
    "semantic_thesaurus": ("vocabulary",),
    "semantic_ontology": ("vocabulary",),
    "sop_to_knowledge_graph": ("ontology",),
}

_ACTIVE_RUN_STATUSES = frozenset({"queued", "running"})


def supported_source_kinds(pipeline_id: str) -> tuple[str, ...]:
    """Return the supported source kinds for a catalogued pipeline id."""
    return COMPATIBILITY_MATRIX.get(pipeline_id, ())


def check_pair_compatibility(
    kind: str,
    pipeline_id: str,
    *,
    params: dict[str, Any] | None = None,
    known_pipelines: frozenset[str] | set[str] | None = None,
) -> dict[str, Any]:
    """Return a single total compatibility verdict for (source kind, pipeline_id).

    Compatibility depends strictly on ``kind`` and ``pipeline_id`` — ``params``
    is accepted for call-site symmetry and never alters the verdict.
    """
    _ = params
    if known_pipelines is not None and pipeline_id not in known_pipelines:
        return {
            "pipeline_id": pipeline_id,
            "kind": kind,
            "ok": False,
            "reason": f"unknown pipeline_id: {pipeline_id}",
        }
    if kind not in VALID_SOURCE_KINDS:
        return {
            "pipeline_id": pipeline_id,
            "kind": kind,
            "ok": False,
            "reason": f"unsupported source kind: {kind}",
        }
    allowed = COMPATIBILITY_MATRIX.get(pipeline_id, ())
    if kind in allowed:
        return {
            "pipeline_id": pipeline_id,
            "kind": kind,
            "ok": True,
            "reason": None,
        }
    if not allowed:
        return {
            "pipeline_id": pipeline_id,
            "kind": kind,
            "ok": False,
            "reason": f"pipeline {pipeline_id} is not compatible with source kind {kind}",
        }
    return {
        "pipeline_id": pipeline_id,
        "kind": kind,
        "ok": False,
        "reason": (
            f"pipeline {pipeline_id} supports {', '.join(allowed)}, "
            f"not {kind}"
        ),
    }


def derive_executable(
    *,
    sources: Sequence[Mapping[str, Any]],
    pairs: Sequence[Mapping[str, Any]],
    layers: Sequence[Mapping[str, Any]],
    busy: Sequence[Mapping[str, Any]],
) -> bool:
    """Derive the single executable boolean from independent gate results."""
    if not sources or not pairs:
        return False
    if any(not bool(s.get("ok")) for s in sources):
        return False
    if any(not bool(p.get("ok")) for p in pairs):
        return False
    if any(not bool(layer.get("ok")) for layer in layers):
        return False
    return not bool(busy)


def first_blocking_reason(report: Mapping[str, Any]) -> str:
    """Return the first human-readable blocking reason from a validation report."""
    for s in report.get("sources") or []:
        if isinstance(s, Mapping) and not s.get("ok"):
            return str(s.get("problem") or f"invalid source: {s.get('source_id')}")
    for p in report.get("pairs") or []:
        if isinstance(p, Mapping) and not p.get("ok"):
            return str(
                p.get("reason")
                or f"incompatible pair: {p.get('pipeline_id')} / {p.get('source_id')}"
            )
    for layer in report.get("layers") or []:
        if isinstance(layer, Mapping) and not layer.get("ok"):
            return str(
                layer.get("reason")
                or f"pipeline {layer.get('pipeline_id')} requires approved layer {layer.get('layer')}"
            )
    for b in report.get("busy") or []:
        if isinstance(b, Mapping):
            return (
                f"pipeline {b.get('pipeline_id')} is busy "
                f"(active run {b.get('active_run_id')})"
            )
    if not (report.get("sources") or []):
        return "at least one source_id is required"
    if not (report.get("pairs") or []):
        return "at least one pipeline_id is required"
    return "batch validation failed"


def _derive_params(
    resolved_sources: list[dict[str, Any]],
    domain: str,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    repository_ids: list[str] = []
    issue_keys: list[str] = []
    page_ids: list[str] = []

    for src in resolved_sources:
        kind = str(src.get("kind") or "")
        target = str(src.get("resolved_target") or src.get("reference") or "").strip()
        if not target:
            continue
        if kind == "gitlab_repo":
            repository_ids.append(target)
        elif kind == "jira_issue":
            issue_keys.append(target)
        elif kind == "doc_url":
            resolved = str(src.get("resolved_target") or "").strip()
            if resolved and not resolved.startswith("space:"):
                page_ids.append(resolved)

    derived: dict[str, Any] = {
        "repository_ids": list(dict.fromkeys(repository_ids)),
        "issue_keys": list(dict.fromkeys(issue_keys)),
        "page_ids": list(dict.fromkeys(page_ids)),
        "domain": domain,
    }
    if overrides:
        for k, v in overrides.items():
            if k not in derived or v is not None:
                derived[k] = v
    return derived


def validate_batch(
    arts: AbstractEakgArtifactStore,
    *,
    domain: str,
    source_ids: Sequence[str],
    pipeline_ids: Sequence[str],
    params: Mapping[str, Any] | None = None,
    pipeline_specs: Mapping[str, Mapping[str, Any]] | None = None,
    layer_has_approved: Callable[[str, str], bool] | None = None,
) -> dict[str, Any]:
    """Evaluate sources, compatibility matrix, layer gates, and busy ledger rows."""
    arts.ensure_schema()
    norm_domain = str(domain or "escrow").strip() or "escrow"

    known_pipelines: set[str] | None = (
        set(pipeline_specs.keys()) if pipeline_specs is not None else None
    )

    source_results: list[dict[str, Any]] = []
    resolved_sources: list[dict[str, Any]] = []
    for sid in source_ids:
        src = get_source(arts, sid)
        if src is None:
            source_results.append(
                {
                    "source_id": sid,
                    "kind": "unknown",
                    "reference": "",
                    "ok": False,
                    "problem": f"unknown source_id: {sid}",
                }
            )
            continue
        resolved_sources.append(src)
        val = src.get("validation")
        if isinstance(val, dict) and val.get("ok") is True:
            source_results.append(
                {
                    "source_id": sid,
                    "kind": src["kind"],
                    "reference": src["reference"],
                    "ok": True,
                    "problem": None,
                }
            )
        elif isinstance(val, dict) and val.get("ok") is False:
            source_results.append(
                {
                    "source_id": sid,
                    "kind": src["kind"],
                    "reference": src["reference"],
                    "ok": False,
                    "problem": str(
                        val.get("problem")
                        or f"{src['kind']} validation failed: {src['reference']}"
                    ),
                }
            )
        else:
            source_results.append(
                {
                    "source_id": sid,
                    "kind": src["kind"],
                    "reference": src["reference"],
                    "ok": False,
                    "problem": f"source {sid} ({src['kind']}: {src['reference']}) has not been validated",
                }
            )

    pair_results: list[dict[str, Any]] = []
    src_by_id = {str(s["source_id"]): s for s in resolved_sources}
    for pid in pipeline_ids:
        for sid in source_ids:
            src = src_by_id.get(sid)
            if src is None:
                pair_results.append(
                    {
                        "pipeline_id": pid,
                        "source_id": sid,
                        "ok": False,
                        "reason": f"unknown source_id: {sid}",
                    }
                )
                continue
            verdict = check_pair_compatibility(
                str(src["kind"]),
                pid,
                params=dict(params or {}),
                known_pipelines=known_pipelines,
            )
            pair_results.append(
                {
                    "pipeline_id": pid,
                    "source_id": sid,
                    "ok": verdict["ok"],
                    "reason": verdict["reason"],
                }
            )

    def _has_approved(dom: str, layer: str) -> bool:
        if layer_has_approved is not None:
            return bool(layer_has_approved(dom, layer))
        return len(approved_layer_rows(arts, dom, layer)) > 0

    layer_results: list[dict[str, Any]] = []
    for pid in pipeline_ids:
        req_layers: Sequence[str] = ()
        if pipeline_specs is not None and pid in pipeline_specs:
            raw_req = pipeline_specs[pid].get("requires_approved_layers")
            if isinstance(raw_req, (list, tuple)):
                req_layers = [str(x) for x in raw_req]
        else:
            req_layers = DEFAULT_REQUIRED_LAYERS.get(pid, ())
        for layer in req_layers:
            ok = _has_approved(norm_domain, layer)
            entry: dict[str, Any] = {
                "pipeline_id": pid,
                "layer": layer,
                "ok": ok,
            }
            if not ok:
                entry["reason"] = (
                    f"pipeline {pid} requires approved '{layer}' layer in domain '{norm_domain}'"
                )
            layer_results.append(entry)

    busy_results: list[dict[str, Any]] = []
    for pid in pipeline_ids:
        for row in arts.list_pipeline_runs(pid, limit=20):
            if str(row.get("status") or "") in _ACTIVE_RUN_STATUSES:
                busy_results.append(
                    {
                        "pipeline_id": pid,
                        "active_run_id": str(row.get("run_id") or ""),
                    }
                )
                break

    derived_params = _derive_params(resolved_sources, norm_domain, params)
    executable = derive_executable(
        sources=source_results,
        pairs=pair_results,
        layers=layer_results,
        busy=busy_results,
    )

    return {
        "executable": executable,
        "sources": source_results,
        "pairs": pair_results,
        "layers": layer_results,
        "busy": busy_results,
        "params": derived_params,
    }
