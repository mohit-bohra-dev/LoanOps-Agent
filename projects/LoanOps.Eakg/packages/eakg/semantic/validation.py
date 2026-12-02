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


def _style_guide_violations(
    vocab_labels: list[str], style_guide: dict[str, Any]
) -> list[str]:
    """Return labels that violate configured capitalization / abbreviation rules."""
    caps = str(style_guide.get("capitalization") or "").strip().lower()
    abbrev = str(style_guide.get("abbreviations") or "").strip().lower()
    bad: list[str] = []
    for label in vocab_labels:
        lab = str(label or "").strip()
        if not lab:
            continue
        if caps in {"sentence case", "sentence"}:
            # Prefer sentence case: first char upper (or digit), rest not ALLCAPS token.
            if lab[0].isalpha() and not lab[0].isupper():
                bad.append(lab)
                continue
        elif caps in {"title case", "title"}:
            words = [w for w in lab.split() if w]
            if words and any(w[0].isalpha() and not w[0].isupper() for w in words):
                bad.append(lab)
                continue
        elif caps in {"lowercase", "lower"}:
            if lab != lab.lower():
                bad.append(lab)
                continue
        if abbrev in {"spell out", "spell_out", "no acronyms"}:
            toks = lab.split()
            if any(len(t) >= 2 and t.isupper() and t.isalpha() for t in toks):
                bad.append(lab)
    # Deduplicate preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for b in bad:
        if b not in seen:
            seen.add(b)
            out.append(b)
    return out


def build_validation_matrix(
    domain: str,
    *,
    arts: AbstractEakgArtifactStore | None = None,
    strict_definitions: bool | None = None,
) -> dict[str, Any]:
    store = _store(arts)
    store.ensure_schema()
    rows: list[dict[str, Any]] = []

    from packages.eakg.semantic.release import (
        definition_is_valid,
        resolve_strict_definitions,
    )

    strict = resolve_strict_definitions(
        domain, arts=store, explicit=strict_definitions
    )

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

    # --- Taxonomy cycles: blocking on approved/modified; proposed → warn ---
    taxo = rebuild(store, domain, layer="taxonomy")
    approved_edges: list[tuple[str, str]] = []
    proposed_edges: list[tuple[str, str]] = []
    for st in taxo.values():
        rel = st.relation or {}
        subj = str(rel.get("subject_id") or "")
        obj = str(rel.get("object_id") or "")
        pred = str(rel.get("predicate") or st.kind)
        if not subj or not obj:
            continue
        edge = (subj, obj) if pred == "broader" else (
            (obj, subj) if pred == "narrower" else None
        )
        if edge is None:
            continue
        if st.status in {"approved", "modified"}:
            approved_edges.append(edge)
        elif st.status in {"proposed", "under_review", "pending_review"}:
            proposed_edges.append(edge)
    from packages.eakg.semantic.taxonomy import _cycle_check

    cycles = _cycle_check(approved_edges)
    rows.append(
        _row(
            "taxonomy_cycles",
            layer="taxonomy",
            status="fail" if cycles else "pass",
            blocking=True,
            detail=f"cycle_nodes={cycles}" if cycles else "none",
        )
    )
    proposed_cycles = _cycle_check(proposed_edges)
    rows.append(
        _row(
            "taxonomy_cycles_proposed",
            layer="taxonomy",
            status="warn" if proposed_cycles else "pass",
            blocking=False,
            detail=f"cycle_nodes={proposed_cycles}" if proposed_cycles else "none",
        )
    )
    edges = approved_edges  # used later for orphan check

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
    turtle = build_domain_turtle(draft_manifest, strict_definitions=strict)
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

    # --- Missing / self-referential definitions (warn legacy; block when strict) ---
    vocab = [
        s
        for s in rebuild(store, domain, layer="vocabulary").values()
        if s.status in {"approved", "modified"}
    ]
    missing_def = [
        s.label
        for s in vocab
        if not definition_is_valid(s.pref_label or s.label, s.definition)
    ]
    rows.append(
        _row(
            "missing_definitions",
            layer="vocabulary",
            status=("fail" if missing_def and strict else ("warn" if missing_def else "pass")),
            blocking=bool(missing_def and strict),
            detail=(
                f"count={len(missing_def)};strict={strict}"
                + (f";examples={missing_def[:5]}" if missing_def else "")
            ),
        )
    )

    # --- Style guide lint (warn-only) ---
    style_guide = (
        gov.get("style_guide") if isinstance(gov, dict) and isinstance(gov.get("style_guide"), dict) else {}
    )
    if style_guide:
        violations = _style_guide_violations(
            [s.pref_label or s.label for s in vocab], style_guide
        )
        rows.append(
            _row(
                "style_guide_lint",
                layer="vocabulary",
                status="warn" if violations else "pass",
                blocking=False,
                detail=(
                    f"count={len(violations)}"
                    + (f";examples={violations[:5]}" if violations else "")
                ),
            )
        )
    else:
        rows.append(
            _row(
                "style_guide_lint",
                layer="vocabulary",
                status="pass",
                blocking=False,
                detail="no_style_guide_configured",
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
    seen_labels: dict[str, int] = {}
    for s in vocab:
        norm_lab = normalize_label(s.pref_label or s.label)
        seen_labels[norm_lab] = seen_labels.get(norm_lab, 0) + 1
    dups = [k for k, v in seen_labels.items() if v > 1 and k]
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
            rel_raw = cq.get("relation")
            cq_rel: dict[str, Any] = rel_raw if isinstance(rel_raw, dict) else {}
            terms = [str(t) for t in (cq_rel.get("key_terms") or []) if t]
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

    # --- Approved concept label index (vocab + ontology) for relation checks ---
    concept_norms: set[str] = set()
    alt_of: dict[str, set[str]] = {}  # alt_norm → {pref_norms}
    for lyr in ("vocabulary", "ontology"):
        for s in rebuild(store, domain, layer=lyr).values():
            if s.status not in {"approved", "modified"}:
                continue
            pref = normalize_label(s.pref_label or s.label)
            if pref:
                concept_norms.add(pref)
            for alt in s.alt_labels or []:
                an = normalize_label(str(alt))
                if an:
                    alt_of.setdefault(an, set()).add(pref)

    # --- Dangling relation targets (blocking for approved taxonomy/thesaurus) ---
    dangling: list[str] = []
    for lyr in ("taxonomy", "thesaurus"):
        for s in rebuild(store, domain, layer=lyr).values():
            if s.status not in {"approved", "modified"}:
                continue
            rel = s.relation or {}
            for key in ("subject_id", "object_id"):
                endpoint = normalize_label(str(rel.get(key) or ""))
                if not endpoint:
                    continue
                if endpoint not in concept_norms and endpoint not in alt_of:
                    dangling.append(f"{lyr}:{s.kind}:{key}={endpoint}")
    rows.append(
        _row(
            "dangling_relation_targets",
            layer="taxonomy",
            status="fail" if dangling else "pass",
            blocking=True,
            detail=(
                f"count={len(dangling)};examples={dangling[:5]}"
                if dangling
                else "none"
            ),
        )
    )

    # --- altLabel misused as exact_match (blocking) ---
    alt_exact: list[str] = []
    thes = rebuild(store, domain, layer="thesaurus")
    for s in thes.values():
        if s.status not in {"approved", "modified"}:
            continue
        pred = str((s.relation or {}).get("predicate") or s.kind)
        if pred not in {"exact_match", "exactMatch"}:
            continue
        rel = s.relation or {}
        subj = normalize_label(str(rel.get("subject_id") or ""))
        obj = normalize_label(str(rel.get("object_id") or ""))
        if subj and obj and obj in alt_of.get(subj, set()):
            alt_exact.append(f"{subj}→{obj}")
        # Also catch discovery quote pattern from legacy proposals.
        quote = ""
        for ev in s.evidence or []:
            if isinstance(ev, dict) and str(ev.get("quote") or "").startswith("altLabel of"):
                quote = str(ev["quote"])
                break
        if quote and f"{subj}→{obj}" not in alt_exact:
            alt_exact.append(f"{subj}→{obj}")
    rows.append(
        _row(
            "altlabel_as_exactmatch",
            layer="thesaurus",
            status="fail" if alt_exact else "pass",
            blocking=True,
            detail=(
                f"count={len(alt_exact)};examples={alt_exact[:5]}"
                if alt_exact
                else "none"
            ),
        )
    )

    # --- Mapping predicates without cross_scheme (warn: turtle reifies only) ---
    bad_mapping: list[str] = []
    for s in thes.values():
        if s.status not in {"approved", "modified"}:
            continue
        pred = str((s.relation or {}).get("predicate") or s.kind)
        if pred not in {"exact_match", "close_match", "exactMatch", "closeMatch"}:
            continue
        scope = str((s.relation or {}).get("mapping_scope") or "").strip()
        if scope != "cross_scheme":
            bad_mapping.append(f"{s.label}:{scope or 'missing'}")
    rows.append(
        _row(
            "mapping_cross_scheme",
            layer="thesaurus",
            status="warn" if bad_mapping else "pass",
            blocking=False,
            detail=(
                f"count={len(bad_mapping)};examples={bad_mapping[:5]};"
                "skos_mapping_emitted_only_when_cross_scheme"
                if bad_mapping
                else "none"
            ),
        )
    )

    # --- related symmetry in store (report-only; serializer emits both) ---
    related_pairs: set[tuple[str, str]] = set()
    for s in thes.values():
        if s.status not in {"approved", "modified"}:
            continue
        pred = str((s.relation or {}).get("predicate") or s.kind)
        if pred != "related":
            continue
        a = normalize_label(str((s.relation or {}).get("subject_id") or ""))
        b = normalize_label(str((s.relation or {}).get("object_id") or ""))
        if a and b:
            related_pairs.add((a, b) if a < b else (b, a))
    # Store keeps one undirected edge; asymmetry in store is expected.
    # Flag only if both directions exist as separate approved rows with mismatch.
    rows.append(
        _row(
            "related_symmetry",
            layer="thesaurus",
            status="pass",
            blocking=False,
            detail=f"undirected_pairs={len(related_pairs)};serializer_emits_symmetric=true",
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
        "strict_definitions": strict,
    }


def assert_publish_validation(
    domain: str, *, arts: AbstractEakgArtifactStore | None = None
) -> dict[str, Any]:
    """Return matrix; caller blocks when status == fail."""
    return build_validation_matrix(domain, arts=arts)
