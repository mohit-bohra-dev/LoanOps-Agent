"""Validation matrix for semantic pack publish (ADR-036 amendment)."""

from __future__ import annotations

from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.semantic.governance import detect_drift, get_governance
from packages.eakg.semantic.release import (
    approved_layer_rows,
    build_domain_turtle,
    rebuild,
)
from packages.eakg.semantic.state import normalize_label


def _store(arts: AbstractEakgArtifactStore | None) -> AbstractEakgArtifactStore:
    return arts or get_eakg_artifact_store()


def _row(
    check: str,
    *,
    layer: str,
    status: str,
    blocking: bool,
    detail: str,
) -> dict[str, Any]:
    return {
        "check": check,
        "layer": layer,
        "status": status,
        "blocking": blocking,
        "detail": detail,
    }


def build_validation_matrix(
    domain: str, *, arts: AbstractEakgArtifactStore | None = None
) -> dict[str, Any]:
    store = _store(arts)
    store.ensure_schema()
    rows: list[dict[str, Any]] = []

    # --- Governance configured? (report; owner check happens at publish) ---
    gov = get_governance(domain, arts=store)
    if gov is None:
        rows.append(
            _row(
                "governance_configured",
                layer="governance",
                status="warn",
                blocking=False,
                detail="unconfigured — publish allowed for back-compat",
            )
        )
    else:
        owners = gov.get("owners") or {}
        n = sum(len(v or []) for v in owners.values()) if isinstance(owners, dict) else 0
        rows.append(
            _row(
                "governance_configured",
                layer="governance",
                status="pass" if n else "fail",
                blocking=bool(n == 0),
                detail=f"owners={n}",
            )
        )

    # --- Taxonomy cycles (blocking) ---
    taxo = rebuild(store, domain, layer="taxonomy")
    edges: list[tuple[str, str]] = []
    for st in taxo.values():
        if st.status not in {"approved", "modified", "proposed"}:
            continue
        rel = st.relation or {}
        subj = str(rel.get("subject_id") or "")
        obj = str(rel.get("object_id") or "")
        pred = str(rel.get("predicate") or st.kind)
        if not subj or not obj:
            continue
        if pred == "broader":
            edges.append((subj, obj))
        elif pred == "narrower":
            edges.append((obj, subj))
    from packages.eakg.semantic.taxonomy import _cycle_check

    cycles = _cycle_check(edges)
    rows.append(
        _row(
            "taxonomy_cycles",
            layer="taxonomy",
            status="fail" if cycles else "pass",
            blocking=True,
            detail=f"cycle_nodes={cycles}" if cycles else "none",
        )
    )

    # --- SHACL on draft turtle (blocking when check ran and failed) ---
    layer_map: dict[str, list[dict[str, Any]]] = {}
    for lyr in (
        "vocabulary",
        "metadata_schema",
        "taxonomy",
        "thesaurus",
        "ontology",
        "competency_question",
    ):
        staged = [
            s.to_dict()
            for s in rebuild(store, domain, layer=lyr).values()
            if s.status in {"approved", "modified"}
        ]
        layer_map[lyr] = staged
    draft_manifest = {
        "domain": domain,
        "version": "draft",
        "candidates": layer_map.get("ontology") or [],
        "layers": layer_map,
    }
    turtle = build_domain_turtle(draft_manifest)
    from packages.eakg.semantic.release import _shacl_self_check

    shacl_raw = _shacl_self_check(turtle)
    shacl: dict[str, Any]
    if isinstance(shacl_raw, dict):
        shacl = shacl_raw
    elif isinstance(shacl_raw, tuple):
        shacl = {
            "ran": True,
            "ok": bool(shacl_raw[0]),
            "conforms": bool(shacl_raw[0]),
            "detail": str(shacl_raw[1] if len(shacl_raw) > 1 else "")[:300],
        }
    else:
        shacl = {"ran": False, "ok": True, "conforms": True, "detail": str(shacl_raw)}
    shacl_ok = bool(shacl.get("ok", True)) if shacl.get("ran") else True
    if "conforms" in shacl:
        shacl_ok = bool(shacl.get("conforms"))
    # Soft-block only when SHACL actually ran and failed.
    rows.append(
        _row(
            "shacl",
            layer="ontology",
            status="pass" if shacl_ok else "fail",
            blocking=bool(shacl.get("ran")) and not shacl_ok,
            detail=str(shacl.get("detail") or shacl)[:300],
        )
    )

    # --- Report-only: missing definitions ---
    vocab = [
        s
        for s in rebuild(store, domain, layer="vocabulary").values()
        if s.status in {"approved", "modified"}
    ]
    missing_def = [s.label for s in vocab if not (s.definition or "").strip()]
    rows.append(
        _row(
            "missing_definitions",
            layer="vocabulary",
            status="warn" if missing_def else "pass",
            blocking=False,
            detail=f"count={len(missing_def)}",
        )
    )

    # --- Report-only: orphan concepts (no taxonomy parent) ---
    children_with_parent: set[str] = set()
    for a, b in edges:
        children_with_parent.add(a)  # a broader b means a has parent b
    orphans = [
        s.label
        for s in vocab
        if normalize_label(s.pref_label or s.label) not in children_with_parent
        and len(vocab) > 1
    ]
    rows.append(
        _row(
            "orphan_concepts",
            layer="taxonomy",
            status="warn" if orphans else "pass",
            blocking=False,
            detail=f"count={len(orphans)}",
        )
    )

    # --- Report-only: duplicate prefLabels ---
    seen: dict[str, int] = {}
    for s in vocab:
        n = normalize_label(s.pref_label or s.label)
        seen[n] = seen.get(n, 0) + 1
    dups = [k for k, v in seen.items() if v > 1 and k]
    rows.append(
        _row(
            "duplicate_pref_labels",
            layer="vocabulary",
            status="warn" if dups else "pass",
            blocking=False,
            detail=f"count={len(dups)}",
        )
    )

    # --- Report-only: competency pass rate (sync coverage only) ---
    cq_rows = approved_layer_rows(store, domain, "competency_question")
    if not cq_rows:
        rows.append(
            _row(
                "competency_coverage",
                layer="competency_question",
                status="warn",
                blocking=False,
                detail="no_approved_cqs",
            )
        )
    else:
        labels = {normalize_label(s.pref_label or s.label) for s in vocab}
        labels |= {
            normalize_label(s.pref_label or s.label)
            for s in rebuild(store, domain, layer="ontology").values()
            if s.status in {"approved", "modified"}
        }
        passed = 0
        for cq in cq_rows:
            rel = cq.get("relation") if isinstance(cq.get("relation"), dict) else {}
            terms = [str(t) for t in (rel.get("key_terms") or []) if t]
            if not terms:
                q = str(cq.get("definition") or cq.get("label") or "")
                terms = q.split()[:4]
            hits = sum(1 for t in terms if normalize_label(t) in labels)
            if terms and hits >= max(1, len(terms) // 2):
                passed += 1
        rate = passed / len(cq_rows)
        rows.append(
            _row(
                "competency_coverage",
                layer="competency_question",
                status="pass" if rate >= 0.5 else "warn",
                blocking=False,
                detail=f"pass_rate={rate:.2f} ({passed}/{len(cq_rows)})",
            )
        )

    # --- Report-only: drift ---
    drift = detect_drift(domain, arts=store)
    rows.append(
        _row(
            "source_drift",
            layer="governance",
            status="warn" if drift.get("count") else "pass",
            blocking=False,
            detail=f"drifted_pages={drift.get('count', 0)}",
        )
    )

    blocking_fails = [
        r for r in rows if r["blocking"] and r["status"] == "fail"
    ]
    return {
        "domain": domain,
        "status": "fail" if blocking_fails else "pass",
        "blocking_failures": len(blocking_fails),
        "rows": rows,
        "shacl": shacl,
        "drift": drift,
    }


def assert_publish_validation(
    domain: str, *, arts: AbstractEakgArtifactStore | None = None
) -> dict[str, Any]:
    """Return matrix; caller blocks when status == fail."""
    return build_validation_matrix(domain, arts=arts)
