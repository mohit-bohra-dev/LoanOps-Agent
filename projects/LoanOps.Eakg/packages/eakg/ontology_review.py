"""Event-sourced ontology review + SemVer publish (ADR-035 Phase 2).

This module intentionally does **not** reuse ``review.decide`` (which only
supports approve/reject and rewrites the proposals jsonl in place). Instead it
appends decision *events* and folds current state via
:func:`packages.eakg.ontology_state.fold_candidates`.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.ontology_state import (
    CANDIDATE_KINDS,
    DECISION_EVENT,
    CandidateState,
    fold_candidates,
    normalize_label,
    ontology_repository_id,
)

from packages.eakg.semantic.state import SENSE_DECIDE_ACTIONS

_DECIDE_ACTIONS = frozenset(
    {
        "approve",
        "reject",
        "merge",
        "modify",
        "unstage",
        "claim",
        "defer",
        "comment",
        "deprecate",
        "split",
        "alt_label",
        *SENSE_DECIDE_ACTIONS,
    }
)
_DOMAINS_KV = "ontology.domains"
_ROUGH_IRI_BASE = "https://loanops.local/ontology/"


class RevisionConflict(RuntimeError):
    """Raised when ``expected_revision`` does not match current state (HTTP 409)."""

    def __init__(self, candidate_id: str, expected: int, actual: int) -> None:
        super().__init__(
            f"revision conflict for {candidate_id}: expected {expected}, found {actual}"
        )
        self.candidate_id = candidate_id
        self.expected = expected
        self.actual = actual


# ---------------------------------------------------------------------------
# Store helpers
# ---------------------------------------------------------------------------
def _store(arts: AbstractEakgArtifactStore | None) -> AbstractEakgArtifactStore:
    store = arts or get_eakg_artifact_store()
    store.ensure_schema()
    return store


def register_domain(arts: AbstractEakgArtifactStore, domain: str) -> None:
    index = arts.get_kv(_DOMAINS_KV) or {}
    domains = list(index.get("domains") or [])
    if domain not in domains:
        domains.append(domain)
        domains.sort()
        arts.put_kv(_DOMAINS_KV, {"domains": domains})


def list_domains(arts: AbstractEakgArtifactStore | None = None) -> list[str]:
    store = _store(arts)
    index = store.get_kv(_DOMAINS_KV) or {}
    return [str(d) for d in (index.get("domains") or [])]


def _rebuild(arts: AbstractEakgArtifactStore, domain: str) -> dict[str, CandidateState]:
    proposals = arts.read_proposals(ontology_repository_id(domain))
    decisions = arts.read_decisions()
    return fold_candidates(proposals, decisions, domain=domain)


def _resolve_domain(arts: AbstractEakgArtifactStore, candidate_id: str) -> str | None:
    for domain in list_domains(arts):
        if candidate_id in _rebuild(arts, domain):
            return domain
    return None


# ---------------------------------------------------------------------------
# Read API
# ---------------------------------------------------------------------------
def list_candidates(
    domain: str,
    status: str | None = None,
    *,
    arts: AbstractEakgArtifactStore | None = None,
) -> list[dict[str, Any]]:
    store = _store(arts)
    states = _rebuild(store, domain)
    rows = [s.to_dict() for s in states.values()]
    if status:
        rows = [r for r in rows if r["status"] == status]
    rows.sort(key=lambda r: (r["kind"], r["normalized_label"]))
    return rows


# ---------------------------------------------------------------------------
# Decide (append-only events + revision locks)
# ---------------------------------------------------------------------------
def decide(
    candidate_id: str,
    action: str,
    *,
    reviewer: str,
    expected_revision: int,
    patch: dict[str, Any] | None = None,
    merge_into: str | None = None,
    domain: str | None = None,
    reason: str | None = None,
    comment: str | None = None,
    rationale: str | None = None,
    arts: AbstractEakgArtifactStore | None = None,
) -> dict[str, Any]:
    t0_decide = time.perf_counter()
    if action not in _DECIDE_ACTIONS:
        raise ValueError(f"action must be one of {sorted(_DECIDE_ACTIONS)}")
    store = _store(arts)
    resolved = domain or _resolve_domain(store, candidate_id)
    if resolved is None:
        # Also search semantic layer repos.
        from packages.eakg.semantic.release import rebuild as semantic_rebuild
        from packages.eakg.semantic.release import list_domains as sem_domains

        for d in sem_domains(store):
            if candidate_id in semantic_rebuild(store, d):
                resolved = d
                break
    if resolved is None:
        raise KeyError(f"unknown candidate: {candidate_id}")
    states = _rebuild(store, resolved)
    current = states.get(candidate_id)
    if current is None:
        from packages.eakg.semantic.release import rebuild as semantic_rebuild

        current_sem = semantic_rebuild(store, resolved).get(candidate_id)
        if current_sem is None:
            raise KeyError(f"unknown candidate: {candidate_id}")
        current = current_sem
        states = {candidate_id: current_sem}
    if int(expected_revision) != current.revision:
        raise RevisionConflict(candidate_id, int(expected_revision), current.revision)

    from packages.eakg.semantic.governance import GovernanceError, assert_decide_allowed

    try:
        assert_decide_allowed(
            action=action,
            reviewer=reviewer,
            candidate=current,
            domain=resolved,
            arts=store,
        )
    except GovernanceError:
        raise

    event: dict[str, Any] = {
        "event": DECISION_EVENT,
        "domain": resolved,
        "candidate_id": candidate_id,
        "action": action,
        "reviewer": reviewer,
        "prior_revision": current.revision,
        "decided_at": utc_now_iso(),
    }
    if action == "alt_label":
        if not merge_into:
            raise ValueError("alt_label requires merge_into")
        patch = dict(patch or {})
        patch.setdefault("alt_label", current.label)

    if action == "split":
        children = (patch or {}).get("children") if isinstance(patch, dict) else None
        if not isinstance(children, list) or len(children) < 2:
            raise ValueError("split requires patch.children with at least 2 entries")
        hashes_seen: set[str] = set()
        for ch in children:
            if not isinstance(ch, dict) or not str(ch.get("label") or "").strip():
                raise ValueError("each split child needs a label")
            for h in ch.get("evidence_quote_hashes") or []:
                hs = str(h)
                if hs in hashes_seen:
                    raise ValueError("split evidence quote hashes must not overlap")
                hashes_seen.add(hs)
        # Materialize child proposals on the same layer as parent.
        from packages.eakg.semantic.state import (
            normalize_label,
            semantic_repository_id,
            signature,
        )

        layer = str(getattr(current, "layer", None) or "ontology")
        parent_ev = list(getattr(current, "evidence", []) or [])
        by_hash = {
            str(e.get("quote_hash") or ""): e
            for e in parent_ev
            if isinstance(e, dict) and e.get("quote_hash")
        }
        repo = (
            ontology_repository_id(resolved)
            if layer == "ontology"
            else semantic_repository_id(resolved, layer)
        )
        for ch in children:
            label = str(ch["label"]).strip()
            kind = str(ch.get("kind") or getattr(current, "kind", "concept"))
            sig = signature(resolved, kind, label, layer=layer)
            ev_hashes = [str(h) for h in (ch.get("evidence_quote_hashes") or [])]
            child_ev = [by_hash[h] for h in ev_hashes if h in by_hash]
            if not child_ev and not ev_hashes:
                child_ev = parent_ev
            now = utc_now_iso()
            store.append_proposal(
                repo,
                {
                    "candidate_id": sig,
                    "domain": resolved,
                    "layer": layer,
                    "kind": kind,
                    "label": label,
                    "pref_label": label,
                    "alt_labels": [],
                    "hidden_labels": [],
                    "definition": str(ch.get("definition") or ""),
                    "normalized_label": normalize_label(label),
                    "signature": sig,
                    "status": "proposed",
                    "source": "split",
                    "proposed_by": reviewer,
                    "evidence": child_ev,
                    "created_at": now,
                    "updated_at": now,
                },
            )

    if action == "approve":
        from packages.eakg.semantic.release import compute_concept_iri
        from packages.eakg.semantic.state import mint_concept_id

        existing_cid = getattr(current, "concept_id", None)
        cid_val = str(existing_cid).strip() if existing_cid else mint_concept_id(candidate_id)
        existing_iri = getattr(current, "concept_iri", None)
        if existing_iri:
            iri_val = str(existing_iri).strip()
        else:
            layer_name = str(getattr(current, "layer", None) or "ontology")
            if layer_name != "ontology":
                from packages.eakg.semantic.release import rebuild as semantic_rebuild

                domain_states = semantic_rebuild(store, resolved, layer=layer_name)
            else:
                domain_states = states
            taken_iris = {
                str(getattr(s, "concept_iri", "") or "")
                for k, s in domain_states.items()
                if k != candidate_id and getattr(s, "concept_iri", None)
            }
            taken_iris.discard("")
            iri_val = compute_concept_iri(
                resolved,
                str(getattr(current, "kind", "concept") or "concept"),
                str(getattr(current, "pref_label", None) or getattr(current, "label", candidate_id)),
                cid_val,
                existing_iris=taken_iris,
            )
        event["concept_id"] = cid_val
        event["concept_iri"] = iri_val

    if action in SENSE_DECIDE_ACTIONS:
        effective_rationale = str(rationale or reason or "").strip()
        if not effective_rationale:
            raise ValueError(f"{action} requires a non-empty rationale")
        event["rationale"] = effective_rationale
        if action == "different_concept":
            # Move selected definition_ids onto a new child candidate (real split).
            from packages.eakg.semantic.state import (
                normalize_label,
                semantic_repository_id,
                signature,
            )

            patch = dict(patch or {})
            move_ids = [str(x) for x in (patch.get("definition_ids") or []) if str(x).strip()]
            parent_defs = [
                d
                for d in (getattr(current, "definitions", None) or [])
                if isinstance(d, dict) and str(d.get("definition_id") or "").strip()
            ]
            parent_ids = {str(d["definition_id"]) for d in parent_defs}
            if not move_ids:
                raise ValueError(
                    "different_concept requires patch.definition_ids "
                    "(definitions that form the new concept)"
                )
            if not set(move_ids) <= parent_ids:
                raise ValueError("different_concept definition_ids must belong to the candidate")
            if set(move_ids) == parent_ids:
                raise ValueError(
                    "different_concept must leave at least one definition on the parent"
                )
            taken_cids = {
                str(getattr(s, "concept_id", "") or "")
                for s in states.values()
                if getattr(s, "concept_id", None)
            }
            taken_cids.discard("")
            supplied = str(patch.get("concept_id") or "").strip()
            if supplied:
                if supplied in taken_cids:
                    raise ValueError(f"concept_id already in use: {supplied}")
                minted = supplied
            else:
                minted = f"cid-{uuid.uuid4().hex[:12]}"
                while minted in taken_cids:
                    minted = f"cid-{uuid.uuid4().hex[:12]}"

            layer = str(getattr(current, "layer", None) or "vocabulary")
            child_label = str(patch.get("label") or getattr(current, "label", "")).strip()
            if not child_label:
                raise ValueError("different_concept child needs a label")
            kind = str(patch.get("kind") or getattr(current, "kind", "concept"))
            child_sig = signature(resolved, kind, child_label, layer=layer)
            # Avoid colliding with an existing candidate_id in this domain.
            if child_sig in states and child_sig != candidate_id:
                child_sig = f"{child_sig}-{minted.replace('cid-', '')[:8]}"
            moved_defs = [dict(d) for d in parent_defs if str(d["definition_id"]) in set(move_ids)]
            moved_hashes = {
                str(r)
                for d in moved_defs
                for r in (d.get("evidence_refs") or [])
                if r
            }
            parent_ev = list(getattr(current, "evidence", []) or [])
            child_ev = [
                e
                for e in parent_ev
                if isinstance(e, dict) and str(e.get("quote_hash") or "") in moved_hashes
            ]
            if not child_ev:
                child_ev = parent_ev
            child_defn = str(moved_defs[0].get("text") or "") if moved_defs else ""
            now = utc_now_iso()
            repo = (
                ontology_repository_id(resolved)
                if layer == "ontology"
                else semantic_repository_id(resolved, layer)
            )
            store.append_proposal(
                repo,
                {
                    "candidate_id": child_sig,
                    "domain": resolved,
                    "layer": layer,
                    "kind": kind,
                    "label": child_label,
                    "pref_label": child_label,
                    "alt_labels": [],
                    "hidden_labels": [],
                    "definition": child_defn,
                    "definitions": moved_defs,
                    "normalized_label": normalize_label(child_label),
                    "signature": child_sig,
                    "status": "proposed",
                    "source": "different_concept",
                    "proposed_by": reviewer,
                    "suggested_layer": str(
                        getattr(current, "suggested_layer", None) or "vocabulary"
                    ),
                    "concept_id": minted,
                    "evidence": child_ev,
                    "created_at": now,
                    "updated_at": now,
                },
            )
            event["concept_id"] = minted
            event["child_candidate_id"] = child_sig
            patch["definition_ids"] = move_ids
            patch["child_candidate_id"] = child_sig
            event["patch"] = patch

    if patch is not None:
        event["patch"] = patch
    if merge_into is not None:
        event["merge_into"] = merge_into
    if reason:
        event["reason"] = reason
    if comment:
        event["comment"] = comment
    store.append_decision(event)

    # Refresh draft staging (approved/modified candidates only).
    _restage_draft(store, resolved)

    # Prefer semantic rebuild when parent lived on a non-ontology layer.
    layer = str(getattr(current, "layer", None) or "ontology")
    dur_ms = round((time.perf_counter() - t0_decide) * 1000.0, 2)
    from packages.eakg.semantic.obs_bridge import (
        emit_semantic_audit,
        emit_stage_envelope,
        record_semantic_metric,
    )

    emit_stage_envelope(
        "ontology.decide",
        domain=resolved,
        layer=layer,
        status="ok",
        duration_ms=dur_ms,
        counts={"input": 1, "output": 1},
        refs={"candidate_id": candidate_id},
        stream="vocab.app",
        action=action,
        actor_id=reviewer,
    )
    record_semantic_metric(
        "semantic.decide.count",
        1.0,
        unit="1",
        attributes={"stage_id": "ontology.decide", "domain": resolved, "layer": layer, "status": "ok"},
    )
    emit_semantic_audit(
        "semantic.decide",
        {
            "schema_version": "1",
            "domain": resolved,
            "layer": layer,
            "candidate_id": candidate_id,
            "action": action,
            "prior_revision": current.revision,
        },
        user_id=reviewer,
    )
    if layer != "ontology":
        from packages.eakg.semantic.release import rebuild as semantic_rebuild

        updated = semantic_rebuild(store, resolved, layer=layer).get(candidate_id)
        return updated.to_dict() if updated is not None else event

    updated = _rebuild(store, resolved).get(candidate_id)
    return updated.to_dict() if updated is not None else event


# ---------------------------------------------------------------------------
# Draft staging
# ---------------------------------------------------------------------------
def _staged_states(states: dict[str, CandidateState]) -> list[CandidateState]:
    return [s for s in states.values() if s.status in {"approved", "modified"}]


def _restage_draft(arts: AbstractEakgArtifactStore, domain: str) -> dict[str, Any]:
    states = _rebuild(arts, domain)
    staged = _staged_states(states)
    draft = {
        "domain": domain,
        "updated_at": utc_now_iso(),
        "candidates": [s.to_dict() for s in staged],
    }
    arts.put_kv(f"ontology.draft.{domain}", draft)
    return draft


def get_draft(domain: str, *, arts: AbstractEakgArtifactStore | None = None) -> dict[str, Any]:
    store = _store(arts)
    return store.get_kv(f"ontology.draft.{domain}") or _restage_draft(store, domain)


# ---------------------------------------------------------------------------
# SemVer
# ---------------------------------------------------------------------------
def parse_semver(version: str) -> tuple[int, int, int]:
    parts = (version or "0.0.0").split(".")
    nums = [int(p) if p.isdigit() else 0 for p in parts[:3]]
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2]


def bump_semver(previous: str, change: str) -> str:
    """Bump ``previous`` by ``change`` in {patch, minor, major}."""
    major, minor, patch = parse_semver(previous)
    if change == "major":
        return f"{major + 1}.0.0"
    if change == "minor":
        return f"{major}.{minor + 1}.0"
    if change == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError("change must be major|minor|patch")


def classify_change(
    staged: list[CandidateState], previous_concepts: set[str]
) -> str:
    """Decide the SemVer bump from staged candidates vs the previous release.

    - rename/remove (a modified or deprecated concept) -> major
    - any brand-new concept/rule/relationship -> minor
    - only synonym additions -> patch
    """
    has_new_concept = False
    for st in staged:
        if st.kind == "synonym_add":
            continue
        # An explicit modify of an existing-but-renamed concept is breaking.
        if st.status == "modified" and st.normalized_label not in previous_concepts:
            return "major"
        if st.normalized_label not in previous_concepts:
            has_new_concept = True
    if has_new_concept:
        return "minor"
    return "patch"


# ---------------------------------------------------------------------------
# Turtle generation (string IRIs — works before Core v4 classes land)
# ---------------------------------------------------------------------------
def _slug(text: str) -> str:
    return normalize_label(text).replace(" ", "_") or "unnamed"


def build_domain_turtle(manifest: dict[str, Any]) -> str:
    """Serialize a release manifest to Turtle using ``loanops:`` string IRIs."""
    from rdflib import Graph, Literal, Namespace, URIRef
    from rdflib.namespace import OWL, RDF, RDFS

    loanops = Namespace(_ROUGH_IRI_BASE)
    domain = str(manifest.get("domain") or "domain")
    g = Graph()
    g.bind("loanops", loanops)
    g.bind("owl", OWL)

    concept_cls = URIRef(loanops["BusinessConcept"])
    rule_cls = URIRef(loanops["BusinessRule"])
    rel_cls = URIRef(loanops["ConceptRelationship"])
    kind_map = {"concept": concept_cls, "rule": rule_cls, "relationship": rel_cls}

    for cand in manifest.get("candidates") or []:
        if not isinstance(cand, dict):
            continue
        kind = str(cand.get("kind") or "concept")
        label = str(cand.get("label") or "")
        iri = URIRef(loanops[f"{domain}/{kind}/{_slug(label)}"])
        g.add((iri, RDF.type, kind_map.get(kind, concept_cls)))
        g.add((iri, RDFS.label, Literal(label)))
        if cand.get("deprecated"):
            g.add((iri, OWL.deprecated, Literal(True)))
            replaced = cand.get("replaced_by")
            if replaced:
                g.add((iri, URIRef(loanops["replacedBy"]), Literal(str(replaced))))
    turtle: str = g.serialize(format="turtle")
    return turtle


def _shacl_self_check(turtle: str) -> dict[str, Any]:
    """Best-effort SHACL self-check; soft-fail when pyshacl/shapes unavailable."""
    try:
        import pyshacl
    except Exception:  # noqa: BLE001
        return {"ran": False, "ok": True, "detail": "pyshacl_unavailable"}

    shapes_path = (
        Path("projects/LoanOps.CapabilityKg/packages/capability_kg/shapes/core.shapes.ttl")
    )
    if not shapes_path.is_file():
        return {"ran": False, "ok": True, "detail": "shapes_missing"}
    try:
        conforms, _graph, text = pyshacl.validate(
            turtle,
            shacl_graph=str(shapes_path),
            data_graph_format="turtle",
            shacl_graph_format="turtle",
            inference="none",
        )
        return {"ran": True, "ok": bool(conforms), "detail": str(text)[:500]}
    except Exception as exc:  # noqa: BLE001 — soft fail on invalid shapes
        return {"ran": True, "ok": False, "error": str(exc)[:300]}


# ---------------------------------------------------------------------------
# Publish / rollback
# ---------------------------------------------------------------------------
def _active_version(arts: AbstractEakgArtifactStore, domain: str) -> str | None:
    pointer = arts.get_kv(f"ontology.active.{domain}")
    if isinstance(pointer, dict) and pointer.get("version"):
        return str(pointer["version"])
    return None


def _release(arts: AbstractEakgArtifactStore, domain: str, version: str) -> dict[str, Any] | None:
    return arts.get_kv(f"ontology.release.{domain}.{version}")


def publish(
    domain: str,
    *,
    reviewer: str,
    arts: AbstractEakgArtifactStore | None = None,
    strict_definitions: bool | None = None,
) -> dict[str, Any]:
    """Publish a pack_schema=2 semantic pack (ADR-036) with ontology back-compat."""
    t0_pub = time.perf_counter()
    from packages.eakg.semantic import release as sem_release
    from packages.eakg.semantic.governance import GovernanceError, assert_publish_allowed
    from packages.eakg.semantic.obs_bridge import emit_semantic_audit, emit_stage_envelope

    store = _store(arts)
    try:
        gov_status = assert_publish_allowed(
            reviewer=reviewer, domain=domain, arts=store
        )
    except GovernanceError as exc:
        return {
            "status": "blocked",
            "error": str(exc),
            "code": exc.code,
            "domain": domain,
        }

    states = _rebuild(store, domain)
    staged = _staged_states(states)
    # Also count approved candidates on other layers.
    other_count = 0
    for lyr in ("vocabulary", "metadata_schema", "taxonomy", "thesaurus", "competency_question"):
        other_count += len(sem_release.approved_layer_rows(store, domain, lyr))
    if not staged and other_count == 0:
        return {"status": "failed", "error": "no_approved_candidates", "domain": domain}

    result = sem_release.publish(
        domain,
        reviewer=reviewer,
        arts=store,
        strict_definitions=strict_definitions,
    )
    if result.get("status") != "ok":
        return {**result, "domain": domain, **gov_status}

    new_version = str(result.get("version") or "")
    change = str(result.get("change") or "patch")
    store.append_decision(
        {
            "event": "ontology.publish",
            "domain": domain,
            "version": new_version,
            "semver_change": change,
            "reviewer": reviewer,
            "decided_at": utc_now_iso(),
            "pack_schema": 2,
        }
    )
    dur_pub_ms = round((time.perf_counter() - t0_pub) * 1000.0, 2)
    concepts_count = len(staged) + other_count
    shacl_res = result.get("shacl")
    emit_stage_envelope(
        "ontology.publish",
        domain=domain,
        layer="ontology",
        status="ok",
        duration_ms=dur_pub_ms,
        counts={"output": concepts_count},
        versions={"pack_version": new_version, "semver_change": change},
        stream="vocab.app",
        actor_id=reviewer,
        shacl=shacl_res,
    )
    emit_semantic_audit(
        "semantic.publish",
        {
            "schema_version": "1",
            "domain": domain,
            "version": new_version,
            "semver_change": change,
            "concepts": concepts_count,
            "shacl": shacl_res,
        },
        user_id=reviewer,
    )
    return {
        "status": "ok",
        "domain": domain,
        "version": new_version,
        "semver_change": change,
        "concepts": len(staged) + other_count,
        **gov_status,
        "shacl": result.get("shacl"),
        "pack_schema": 2,
    }


def rollback(
    domain: str,
    version: str,
    *,
    reviewer: str,
    arts: AbstractEakgArtifactStore | None = None,
) -> dict[str, Any]:
    store = _store(arts)
    release = _release(store, domain, version)
    if release is None:
        return {"status": "failed", "error": f"unknown_release:{version}", "domain": domain}
    now = utc_now_iso()
    store.put_kv(
        f"ontology.active.{domain}",
        {"domain": domain, "version": version, "rolled_back_at": now},
    )
    store.append_decision(
        {
            "event": "ontology.rollback",
            "domain": domain,
            "version": version,
            "reviewer": reviewer,
            "decided_at": now,
        }
    )
    return {"status": "ok", "domain": domain, "version": version}


def export_git(
    domain: str,
    version: str,
    root: Path = Path("data/ontology/domains"),
    *,
    arts: AbstractEakgArtifactStore | None = None,
) -> dict[str, Any]:
    store = _store(arts)
    release = _release(store, domain, version)
    if release is None:
        return {"status": "failed", "error": f"unknown_release:{version}"}
    dest = Path(root) / domain / version
    dest.mkdir(parents=True, exist_ok=True)
    turtle = str(release.get("turtle") or build_domain_turtle(release))
    (dest / "extension.ttl").write_text(turtle, encoding="utf-8")
    (dest / "manifest.json").write_text(
        json.dumps({k: v for k, v in release.items() if k != "turtle"}, indent=2),
        encoding="utf-8",
    )
    return {"status": "ok", "path": str(dest), "domain": domain, "version": version}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="python -m packages.eakg.ontology_review")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List candidates for a domain")
    p_list.add_argument("--domain", required=True)
    p_list.add_argument("--status", default="")

    p_dec = sub.add_parser("decide", help="Decide one candidate")
    p_dec.add_argument("--id", required=True)
    p_dec.add_argument("--action", required=True, choices=sorted(_DECIDE_ACTIONS))
    p_dec.add_argument("--reviewer", default="cli")
    p_dec.add_argument("--revision", type=int, required=True)
    p_dec.add_argument("--label", default="", help="modify: new label")
    p_dec.add_argument("--kind", default="", help="modify: new kind")
    p_dec.add_argument("--merge-into", default="")

    p_pub = sub.add_parser("publish", help="Publish the approved draft")
    p_pub.add_argument("--domain", required=True)
    p_pub.add_argument("--reviewer", default="cli")

    p_rb = sub.add_parser("rollback", help="Flip active pointer to a prior version")
    p_rb.add_argument("--domain", required=True)
    p_rb.add_argument("--version", required=True)
    p_rb.add_argument("--reviewer", default="cli")

    p_ex = sub.add_parser("export-git", help="Write extension.ttl + manifest.json")
    p_ex.add_argument("--domain", required=True)
    p_ex.add_argument("--version", required=True)
    p_ex.add_argument("--root", default="data/ontology/domains")

    args = parser.parse_args(argv)

    if args.cmd == "list":
        rows = list_candidates(args.domain, args.status or None)
        print(json.dumps(rows, indent=2))
        return 0

    if args.cmd == "decide":
        patch: dict[str, Any] | None = None
        if args.label or args.kind:
            patch = {}
            if args.label:
                patch["label"] = args.label
            if args.kind:
                patch["kind"] = args.kind
        try:
            out = decide(
                args.id,
                args.action,
                reviewer=args.reviewer,
                expected_revision=args.revision,
                patch=patch,
                merge_into=args.merge_into or None,
            )
        except RevisionConflict as exc:
            print(json.dumps({"status": "conflict", "error": str(exc)}))
            return 2
        print(json.dumps(out, indent=2))
        return 0

    if args.cmd == "publish":
        print(json.dumps(publish(args.domain, reviewer=args.reviewer), indent=2))
        return 0

    if args.cmd == "rollback":
        print(json.dumps(rollback(args.domain, args.version, reviewer=args.reviewer), indent=2))
        return 0

    if args.cmd == "export-git":
        print(
            json.dumps(
                export_git(args.domain, args.version, Path(args.root)),
                indent=2,
            )
        )
        return 0

    return 1


# Keep a reference so linters don't flag the imported constants as unused.
_ = (CANDIDATE_KINDS,)


if __name__ == "__main__":
    raise SystemExit(main())
