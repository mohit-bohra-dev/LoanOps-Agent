"""Contextual concept resolution query service (ADR-038 Phase 5/6).

Serves ``GET /ontology/concepts/resolve`` from active SKOS packs (published
knowledge only by default; optional ``include_candidates=True`` marks
unpublished candidates as ``authoritative=False``). Query service only; no agents.
"""

from __future__ import annotations

from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.semantic.release import (
    active_version,
    approved_definitions,
    get_release,
    list_domains,
    rebuild,
)
from packages.eakg.semantic.state import normalize_label

_NON_AUTHORITATIVE_STATUSES = frozenset(
    {"rejected", "merged", "deprecated", "split", "unstaged"}
)


def _matches_term(row: dict[str, Any], norm_term: str, raw_term: str) -> bool:
    if not norm_term and not raw_term:
        return False
    lab = str(row.get("pref_label") or row.get("label") or "").strip()
    nlab = str(row.get("normalized_label") or normalize_label(lab))
    if norm_term and nlab == norm_term:
        return True
    if raw_term and lab.lower() == raw_term:
        return True
    for alt in row.get("alt_labels") or []:
        as_str = str(alt).strip()
        if (norm_term and normalize_label(as_str) == norm_term) or (
            raw_term and as_str.lower() == raw_term
        ):
            return True
    return False


def _is_unscoped(defn: dict[str, Any]) -> bool:
    ctx_raw = defn.get("context")
    ctx: dict[str, Any] = ctx_raw if isinstance(ctx_raw, dict) else {}
    return not (
        str(ctx.get("department") or "").strip()
        or str(ctx.get("application") or "").strip()
        or str(ctx.get("process") or "").strip()
    )


def _filter_definitions(
    definitions: list[dict[str, Any]],
    *,
    department: str | None,
    application: str | None,
    process: str | None,
) -> tuple[list[dict[str, Any]], str]:
    """Return (filtered defs, match_mode).

    match_mode is ``exact``, ``unscoped_fallback``, or ``all``.
    """
    dept_f = (department or "").strip().lower()
    app_f = (application or "").strip().lower()
    proc_f = (process or "").strip().lower()
    all_defs = [d for d in definitions if isinstance(d, dict)]
    if not (dept_f or app_f or proc_f):
        return all_defs, "all"

    matched: list[dict[str, Any]] = []
    for d in all_defs:
        ctx_raw = d.get("context")
        ctx: dict[str, Any] = ctx_raw if isinstance(ctx_raw, dict) else {}
        if dept_f and str(ctx.get("department") or "").strip().lower() != dept_f:
            continue
        if app_f and str(ctx.get("application") or "").strip().lower() != app_f:
            continue
        if proc_f and str(ctx.get("process") or "").strip().lower() != proc_f:
            continue
        matched.append(d)
    if matched:
        return matched, "exact"
    unscoped = [d for d in all_defs if _is_unscoped(d)]
    if unscoped:
        return unscoped, "unscoped_fallback"
    return [], "none"


def _related_concepts(row: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    rel = row.get("relation")
    if isinstance(rel, dict) and (rel.get("object_id") or rel.get("object_label")):
        out.append(
            {
                "predicate": str(rel.get("predicate") or "related"),
                "target_id": str(rel.get("object_id") or ""),
                "target_label": str(rel.get("object_label") or ""),
                "origin": str(rel.get("origin") or "steward"),
            }
        )
    for sug in row.get("duplicate_of_suggestions") or []:
        if isinstance(sug, dict):
            out.append(
                {
                    "predicate": str(sug.get("relation_type") or "related"),
                    "target_id": str(sug.get("candidate_id") or ""),
                    "target_label": str(sug.get("label") or ""),
                    "origin": str(sug.get("origin") or "inferred"),
                }
            )
    return out


def _sense_payload(
    row: dict[str, Any],
    *,
    domain: str,
    filtered_defs: list[dict[str, Any]],
    match_mode: str,
    pack_version: str | None,
    authoritative: bool,
) -> dict[str, Any]:
    return {
        "concept_id": row.get("concept_id"),
        "concept_iri": row.get("concept_iri"),
        "candidate_id": str(row.get("candidate_id") or ""),
        "domain": str(row.get("domain") or domain),
        "layer": str(row.get("layer") or "vocabulary"),
        "kind": str(row.get("kind") or "concept"),
        "label": str(row.get("pref_label") or row.get("label") or ""),
        "definition": str(row.get("definition") or ""),
        "definitions": filtered_defs,
        "related_concepts": _related_concepts(row),
        "evidence": list(row.get("evidence") or []),
        "status": str(row.get("status") or ("approved" if authoritative else "proposed")),
        "pack_version": pack_version,
        "authoritative": authoritative,
        "context_match": match_mode,
    }


def resolve_concepts(
    term: str,
    *,
    domain: str | None = None,
    department: str | None = None,
    application: str | None = None,
    process: str | None = None,
    include_candidates: bool = False,
    arts: AbstractEakgArtifactStore | None = None,
) -> dict[str, Any]:
    """Resolve a term + optional context against active published packs."""
    store = arts or get_eakg_artifact_store()
    store.ensure_schema()

    raw_term = term.strip().lower()
    norm_term = normalize_label(term)
    has_ctx_filter = bool(
        (department or "").strip() or (application or "").strip() or (process or "").strip()
    )
    target_domains = [domain.strip()] if (domain and domain.strip()) else list_domains(store)

    matches: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for dom in target_domains:
        ver = active_version(store, dom)
        if ver:
            manifest = get_release(store, dom, ver) or {}
            pack_rows: list[dict[str, Any]] = []
            for r in manifest.get("candidates") or []:
                if isinstance(r, dict):
                    pack_rows.append(r)
            layers = manifest.get("layers")
            if isinstance(layers, dict):
                for lrows in layers.values():
                    if isinstance(lrows, list):
                        for r in lrows:
                            if isinstance(r, dict):
                                pack_rows.append(r)

            for row in pack_rows:
                cid = str(row.get("candidate_id") or "")
                if not cid or cid in seen_ids:
                    continue
                if not _matches_term(row, norm_term, raw_term):
                    continue
                # Published packs should already be approved-only; re-filter defensively.
                all_defs = approved_definitions(list(row.get("definitions") or []))
                filtered_defs, match_mode = _filter_definitions(
                    all_defs,
                    department=department,
                    application=application,
                    process=process,
                )
                if has_ctx_filter and match_mode == "none" and all_defs:
                    continue
                if has_ctx_filter and match_mode == "none" and not all_defs:
                    # Legacy pack row with only scalar definition — keep if no ctx dims.
                    if not str(row.get("definition") or "").strip():
                        continue
                    match_mode = "unscoped_fallback"
                seen_ids.add(cid)
                matches.append(
                    _sense_payload(
                        row,
                        domain=dom,
                        filtered_defs=filtered_defs,
                        match_mode=match_mode,
                        pack_version=ver,
                        authoritative=True,
                    )
                )

        if include_candidates:
            states = rebuild(store, dom, layer="vocabulary")
            for cid, cand in states.items():
                if cid in seen_ids:
                    continue
                if cand.status in _NON_AUTHORITATIVE_STATUSES:
                    continue
                if cand.status in {"approved", "modified"} and ver:
                    # Already covered by pack when published.
                    continue
                row = cand.to_dict()
                if not _matches_term(row, norm_term, raw_term):
                    continue
                # Candidates are never authoritative; still hide rejected defs.
                raw_defs = [d for d in (row.get("definitions") or []) if isinstance(d, dict)]
                visible = [
                    d
                    for d in raw_defs
                    if str(d.get("status") or "").lower() not in {"rejected"}
                ]
                filtered_defs, match_mode = _filter_definitions(
                    visible,
                    department=department,
                    application=application,
                    process=process,
                )
                if has_ctx_filter and match_mode == "none":
                    continue
                seen_ids.add(cid)
                matches.append(
                    _sense_payload(
                        row,
                        domain=dom,
                        filtered_defs=filtered_defs,
                        match_mode=match_mode,
                        pack_version=None,
                        authoritative=False,
                    )
                )

    ambiguous = len(matches) > 1 or (
        len(matches) == 1
        and len(matches[0].get("definitions") or []) > 1
        and not has_ctx_filter
    )

    return {
        "term": term,
        "domain": domain,
        "context": {
            "department": department or "",
            "application": application or "",
            "process": process or "",
        },
        "include_candidates": include_candidates,
        "ambiguous": ambiguous,
        "count": len(matches),
        "senses": matches,
    }
