"""Event-sourced semantic candidate state (ADR-036).

Generalizes ADR-035 ontology candidates with a ``layer`` field. Legacy
``ontology:<domain>`` proposals are treated as ``layer=ontology``.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

LAYERS = frozenset(
    {
        "vocabulary",
        "metadata_schema",
        "taxonomy",
        "thesaurus",
        "ontology",
        "competency_question",
    }
)

SEMANTIC_KINDS = frozenset(
    {
        # vocabulary / ontology (legacy ADR-035)
        "concept",
        "rule",
        "relationship",
        "process_step",
        "synonym_add",
        # vocabulary extras
        "pref_term",
        "alt_label",
        "acronym",
        "definition",
        # metadata
        "metadata_field",
        "metadata_gap",
        "allowed_value",
        # taxonomy / thesaurus
        "broader",
        "narrower",
        "related",
        "exact_match",
        "close_match",
        # ontology extensions
        "class",
        "subclass_of",
        "object_property",
        "data_property",
        "domain",
        "range",
        "cardinality",
        "constraint",
        # competency questions
        "competency_question",
    }
)

# New statuses + legacy aliases (pending_review ≡ proposed).
SEMANTIC_STATUSES = frozenset(
    {
        "discovered",
        "proposed",
        "under_review",
        "approved",
        "rejected",
        "deferred",
        "deprecated",
        "merged",
        "modified",
        "unstaged",
        "split",
        "pending_review",  # legacy → treated as proposed in fold
    }
)

DECISION_EVENT = "ontology.decision"

SENSE_DECIDE_ACTIONS = frozenset(
    {
        "same_concept",
        "contextual_definition",
        "different_concept",
        "related_concept",
        "insufficient_evidence",
        "needs_clarification",
    }
)

_WS = re.compile(r"[^a-z0-9]+")
# Split camelCase / PascalCase before lowercasing (identifier-aware v2).
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

# Back-compat alias used by ontology_state wrappers.
CANDIDATE_KINDS = frozenset(
    {"concept", "rule", "relationship", "process_step", "synonym_add"}
)
CANDIDATE_STATUSES = frozenset(
    {"pending_review", "approved", "rejected", "merged", "modified", "unstaged"}
)


def normalize_label(label: str) -> str:
    """Match key for phrase and identifier forms (camel/snake/kebab)."""
    s = str(label).replace("_", " ").replace("-", " ")
    s = _CAMEL.sub(" ", s)
    return _WS.sub(" ", s.lower()).strip()


def normalize_label_v1(label: str) -> str:
    """Pre-identifier-split normalization (for signature migration)."""
    return _WS.sub(" ", str(label).lower()).strip()


def quote_hash(quote: str) -> str:
    return hashlib.sha256(str(quote).encode("utf-8")).hexdigest()[:16]


def evidence_source_key(ev: dict[str, Any]) -> str:
    """Stable key for one evidence occurrence (distinct-source counting)."""
    if not isinstance(ev, dict):
        return ""
    source_type = str(ev.get("source_type") or "")
    source_id = str(ev.get("source_id") or "")
    if not source_type and ev.get("page_id"):
        source_type = "sop_page"
        source_id = str(ev.get("page_id") or "")
    if not source_id:
        source_id = str(ev.get("page_id") or ev.get("quote_hash") or quote_hash(str(ev.get("quote") or "")))
    return f"{source_type}:{source_id}"


def distinct_source_count(evidence: list[dict[str, Any]]) -> int:
    keys = {evidence_source_key(e) for e in evidence if isinstance(e, dict)}
    keys.discard("")
    keys.discard(":")
    return len(keys)


def coerce_evidence(ev: dict[str, Any]) -> dict[str, Any]:
    """Normalize legacy page_id/section_key evidence into locator shape."""
    if not isinstance(ev, dict):
        return {}
    out = dict(ev)
    if not out.get("source_type") and out.get("page_id"):
        out["source_type"] = "sop_page"
        out.setdefault("source_id", str(out["page_id"]))
        out.setdefault(
            "locator",
            {
                "page_id": str(out.get("page_id") or ""),
                "section_key": str(out.get("section_key") or ""),
            },
        )
    out.setdefault("stale", False)
    if not out.get("quote_hash") and out.get("quote"):
        out["quote_hash"] = quote_hash(str(out["quote"]))
    return out


def mint_concept_id(candidate_id: str) -> str:
    """Deterministic concept_id minted at first approval."""
    digest = hashlib.sha256(str(candidate_id).encode("utf-8")).hexdigest()[:10]
    return f"cid-{digest}"


def signature(domain: str, kind: str, label: str, *, layer: str = "ontology") -> str:
    norm = normalize_label(label)
    blob = f"{domain}|{layer}|{kind}|{norm}".encode()
    # Legacy ontology signatures omit layer so existing ids stay stable.
    if layer == "ontology" and kind in CANDIDATE_KINDS:
        blob = f"{domain}|{kind}|{norm}".encode()
    return hashlib.sha256(blob).hexdigest()


def ontology_repository_id(domain: str) -> str:
    """Legacy ADR-035 proposals repository id."""
    return f"ontology:{domain}"


def semantic_repository_id(domain: str, layer: str = "ontology") -> str:
    if layer == "ontology":
        return ontology_repository_id(domain)
    return f"semantic:{layer}:{domain}"


def legacy_status(status: str) -> str:
    """Map ADR-036 statuses to ADR-035 display names where needed."""
    if status == "proposed":
        return "pending_review"
    return status


def _normalize_incoming_status(status: str) -> str:
    if status == "pending_review":
        return "proposed"
    return status if status in SEMANTIC_STATUSES else "proposed"


@dataclass
class SemanticCandidate:
    """Folded view of one candidate across proposal + decision streams."""

    candidate_id: str
    domain: str
    kind: str
    label: str
    normalized_label: str
    signature: str
    layer: str = "ontology"
    status: str = "proposed"
    source: str = "structural"
    evidence: list[dict[str, Any]] = field(default_factory=list)
    merge_into: str | None = None
    revision: int = 0
    created_at: str = ""
    updated_at: str = ""
    pref_label: str = ""
    alt_labels: list[str] = field(default_factory=list)
    hidden_labels: list[str] = field(default_factory=list)
    source_forms: list[str] = field(default_factory=list)
    definition: str = ""
    definitions: list[dict[str, Any]] = field(default_factory=list)
    confidence: float = 0.0
    ambiguous: bool = False
    relation: dict[str, Any] | None = None
    duplicate_of_suggestions: list[dict[str, Any]] = field(default_factory=list)
    comments: list[dict[str, Any]] = field(default_factory=list)
    proposed_by: str = ""
    suggested_layer: str = "vocabulary"
    concept_id: str | None = None
    concept_iri: str | None = None
    sense_suggestions: list[dict[str, Any]] = field(default_factory=list)
    sense_decisions: list[dict[str, Any]] = field(default_factory=list)
    label_generated: bool | None = None
    extraction: dict[str, Any] | None = None
    signals: dict[str, Any] | None = None
    composite_score: float | None = None

    @property
    def evidence_page_count(self) -> int:
        """Distinct sources (legacy name kept for API back-compat)."""
        return distinct_source_count(self.evidence)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "candidate_id": self.candidate_id,
            "domain": self.domain,
            "layer": self.layer,
            "kind": self.kind,
            "label": self.label,
            "normalized_label": self.normalized_label,
            "signature": self.signature,
            # Emit legacy pending_review for ontology UI back-compat when proposed.
            "status": (
                "pending_review"
                if self.status == "proposed" and self.layer == "ontology"
                else self.status
            ),
            "source": self.source,
            "evidence": self.evidence,
            "evidence_page_count": self.evidence_page_count,
            "distinct_source_count": self.evidence_page_count,
            "merge_into": self.merge_into,
            "revision": self.revision,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "pref_label": self.pref_label or self.label,
            "alt_labels": self.alt_labels,
            "hidden_labels": self.hidden_labels,
            "definition": self.definition,
            "definitions": self.definitions,
            "confidence": self.confidence,
            "ambiguous": self.ambiguous,
            "relation": self.relation,
            "duplicate_of_suggestions": self.duplicate_of_suggestions,
            "comments": self.comments,
            "proposed_by": self.proposed_by,
            "suggested_layer": self.suggested_layer,
            "sense_suggestions": self.sense_suggestions,
        }
        if self.concept_id:
            out["concept_id"] = self.concept_id
        if self.concept_iri:
            out["concept_iri"] = self.concept_iri
        if self.sense_decisions:
            out["sense_decisions"] = self.sense_decisions
        if self.source_forms:
            out["source_forms"] = self.source_forms
        if self.label_generated is not None:
            out["label_generated"] = self.label_generated
        if self.extraction is not None:
            out["extraction"] = self.extraction
        if self.signals is not None:
            out["signals"] = self.signals
        if self.composite_score is not None:
            out["composite_score"] = self.composite_score
        return out


# Alias for ADR-035 imports.
CandidateState = SemanticCandidate


def _merge_evidence(
    base: list[dict[str, Any]], incoming: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for ev in [*base, *incoming]:
        if not isinstance(ev, dict):
            continue
        ev = coerce_evidence(ev)
        key = str(ev.get("quote_hash") or quote_hash(str(ev.get("quote") or "")))
        ev = {**ev, "quote_hash": key}
        seen[key] = ev
    return list(seen.values())


def _union_labels(base: list[str], incoming: list[str]) -> list[str]:
    """Order-preserving union; case-insensitive dedupe keeps first spelling."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in [*base, *incoming]:
        s = str(raw).strip()
        if not s:
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def _merge_definitions(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Union contextual definitions by definition_id, merging evidence_refs."""
    out: list[dict[str, Any]] = [dict(d) for d in existing if isinstance(d, dict)]
    by_id: dict[str, dict[str, Any]] = {}
    for d in out:
        did = str(d.get("definition_id") or "")
        if did:
            by_id[did] = d
    for raw in incoming:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        did = str(item.get("definition_id") or "")
        if not did:
            text = str(item.get("text") or "").strip().lower()
            ctx_raw = item.get("context")
            ctx: dict[str, Any] = ctx_raw if isinstance(ctx_raw, dict) else {}
            key = f"{text}|{ctx.get('department', '')}|{ctx.get('application', '')}"
            did = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
            item["definition_id"] = did
        if did in by_id:
            target = by_id[did]
            refs = [str(r) for r in (target.get("evidence_refs") or []) if r]
            for r in item.get("evidence_refs") or []:
                rs = str(r)
                if rs and rs not in refs:
                    refs.append(rs)
            target["evidence_refs"] = refs
        else:
            by_id[did] = item
            out.append(item)
    return out


def _primary_definition(definitions: list[dict[str, Any]], fallback: str) -> str:
    """Return primary approved definition text, else first definition text, else fallback."""
    for d in definitions:
        if str(d.get("status") or "") == "approved" and str(d.get("text") or "").strip():
            return str(d["text"]).strip()
    for d in definitions:
        if str(d.get("text") or "").strip():
            return str(d["text"]).strip()
    return fallback


def _apply_score_fields(existing: SemanticCandidate, row: dict[str, Any]) -> None:
    """Keep signals/score/extraction from highest composite_score (tie → latest)."""
    incoming_score = row.get("composite_score")
    if incoming_score is None and not (
        row.get("signals") is not None
        or row.get("extraction") is not None
        or row.get("label_generated") is not None
    ):
        return
    new_score = float(incoming_score) if incoming_score is not None else None
    old_score = existing.composite_score
    take = old_score is None or (new_score is not None and new_score >= old_score)
    if not take:
        return
    if new_score is not None:
        existing.composite_score = new_score
    if isinstance(row.get("signals"), dict):
        existing.signals = dict(row["signals"])
    if isinstance(row.get("extraction"), dict):
        existing.extraction = dict(row["extraction"])
    if row.get("label_generated") is not None:
        existing.label_generated = bool(row["label_generated"])


def fold_candidates(
    proposals: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    *,
    domain: str,
    layer: str | None = None,
) -> dict[str, SemanticCandidate]:
    """Rebuild candidate state for one domain (optionally one layer)."""
    states: dict[str, SemanticCandidate] = {}

    for row in proposals:
        if not isinstance(row, dict):
            continue
        row_layer = str(row.get("layer") or "ontology")
        if layer is not None and row_layer != layer:
            continue
        cid = str(row.get("candidate_id") or row.get("signature") or "")
        if not cid:
            continue
        existing = states.get(cid)
        if existing is None:
            score_raw = row.get("composite_score")
            defs = _merge_definitions([], list(row.get("definitions") or []))
            scalar_def = _primary_definition(defs, str(row.get("definition") or ""))
            states[cid] = SemanticCandidate(
                candidate_id=cid,
                domain=str(row.get("domain") or domain),
                layer=row_layer,
                kind=str(row.get("kind") or "concept"),
                label=str(row.get("label") or ""),
                normalized_label=str(
                    row.get("normalized_label") or normalize_label(str(row.get("label") or ""))
                ),
                signature=str(row.get("signature") or cid),
                source=str(row.get("source") or "structural"),
                evidence=_merge_evidence([], list(row.get("evidence") or [])),
                created_at=str(row.get("created_at") or row.get("updated_at") or ""),
                updated_at=str(row.get("updated_at") or row.get("created_at") or ""),
                pref_label=str(row.get("pref_label") or row.get("label") or ""),
                alt_labels=[str(x) for x in (row.get("alt_labels") or []) if x],
                hidden_labels=[str(x) for x in (row.get("hidden_labels") or []) if x],
                source_forms=[str(x) for x in (row.get("source_forms") or []) if x],
                definition=scalar_def,
                definitions=defs,
                confidence=float(row.get("confidence") or 0.0),
                ambiguous=bool(row.get("ambiguous") or False),
                relation=row.get("relation") if isinstance(row.get("relation"), dict) else None,
                duplicate_of_suggestions=list(row.get("duplicate_of_suggestions") or []),
                status=_normalize_incoming_status(str(row.get("status") or "proposed")),
                proposed_by=str(row.get("proposed_by") or ""),
                suggested_layer=str(row.get("suggested_layer") or "vocabulary"),
                label_generated=(
                    bool(row["label_generated"]) if row.get("label_generated") is not None else None
                ),
                extraction=(
                    dict(row["extraction"]) if isinstance(row.get("extraction"), dict) else None
                ),
                signals=dict(row["signals"]) if isinstance(row.get("signals"), dict) else None,
                composite_score=float(score_raw) if score_raw is not None else None,
                sense_suggestions=list(row.get("sense_suggestions") or []),
                sense_decisions=list(row.get("sense_decisions") or []),
            )
        else:
            # Proposals never overwrite steward-owned status / merge_into / revision.
            existing.label = str(row.get("label") or existing.label)
            existing.kind = str(row.get("kind") or existing.kind)
            existing.evidence = _merge_evidence(existing.evidence, list(row.get("evidence") or []))
            existing.updated_at = str(row.get("updated_at") or existing.updated_at)
            if row.get("sense_suggestions"):
                existing.sense_suggestions = list(row["sense_suggestions"])
            if row.get("sense_decisions"):
                # Prefer steward decisions from the event stream; only fill if empty.
                if not existing.sense_decisions:
                    existing.sense_decisions = list(row["sense_decisions"])
            if row.get("pref_label"):
                existing.pref_label = str(row["pref_label"])
            if row.get("alt_labels"):
                existing.alt_labels = _union_labels(
                    existing.alt_labels, [str(x) for x in row["alt_labels"] if x]
                )
            if row.get("hidden_labels"):
                existing.hidden_labels = _union_labels(
                    existing.hidden_labels, [str(x) for x in row["hidden_labels"] if x]
                )
            if row.get("source_forms"):
                existing.source_forms = _union_labels(
                    existing.source_forms, [str(x) for x in row["source_forms"] if x]
                )
            if row.get("definitions"):
                existing.definitions = _merge_definitions(
                    existing.definitions, list(row["definitions"])
                )
            if row.get("definition"):
                existing.definition = _primary_definition(
                    existing.definitions, str(row["definition"])
                )
            elif existing.definitions:
                existing.definition = _primary_definition(existing.definitions, existing.definition)
            if row.get("duplicate_of_suggestions"):
                existing.duplicate_of_suggestions = list(row["duplicate_of_suggestions"])
            if row.get("confidence") is not None:
                existing.confidence = float(row["confidence"])
            if row.get("proposed_by") and not existing.proposed_by:
                existing.proposed_by = str(row["proposed_by"])
            if row.get("suggested_layer"):
                existing.suggested_layer = str(row["suggested_layer"])
            _apply_score_fields(existing, row)

    ordered = sorted(
        (d for d in decisions if isinstance(d, dict) and d.get("event") == DECISION_EVENT),
        key=lambda d: str(d.get("decided_at") or ""),
    )
    for ev in ordered:
        if str(ev.get("domain") or "") != domain:
            continue
        cid = str(ev.get("candidate_id") or "")
        st = states.get(cid)
        if st is None:
            continue
        if layer is not None and st.layer != layer:
            continue
        action = str(ev.get("action") or "")
        st.revision += 1
        st.updated_at = str(ev.get("decided_at") or st.updated_at)
        if action == "approve":
            st.status = "approved"
            if ev.get("concept_id"):
                st.concept_id = str(ev["concept_id"])
            if ev.get("concept_iri"):
                st.concept_iri = str(ev["concept_iri"])
            # Steward approval stamps relation provenance for taxonomy/thesaurus edges.
            if st.relation and isinstance(st.relation, dict):
                rel = dict(st.relation)
                rel["origin"] = "steward"
                rel["status"] = "approved"
                st.relation = rel
        elif action == "reject":
            st.status = "rejected"
        elif action == "unstage":
            st.status = "unstaged"
        elif action == "merge":
            st.status = "merged"
            st.merge_into = str(ev.get("merge_into") or "") or None
        elif action == "alt_label":
            # Attach this candidate as altLabel on merge_into target.
            st.status = "merged"
            st.merge_into = str(ev.get("merge_into") or "") or None
            target_id = st.merge_into or ""
            target = states.get(target_id)
            alt = str((ev.get("patch") or {}).get("alt_label") or st.label)
            if target is not None and alt:
                labels = list(target.alt_labels)
                if alt not in labels:
                    labels.append(alt)
                target.alt_labels = labels
                target.updated_at = st.updated_at
        elif action == "split":
            st.status = "split"
        elif action == "modify":
            st.status = "modified"
            patch = ev.get("patch")
            if isinstance(patch, dict):
                if patch.get("label"):
                    st.label = str(patch["label"])
                    st.normalized_label = normalize_label(st.label)
                    st.pref_label = st.label
                if patch.get("kind"):
                    st.kind = str(patch["kind"])
                if patch.get("definition") is not None:
                    st.definition = str(patch["definition"])
                if isinstance(patch.get("definitions"), list):
                    for upd in patch["definitions"]:
                        if not isinstance(upd, dict):
                            continue
                        uid = str(upd.get("definition_id") or "")
                        for d in st.definitions:
                            if uid and str(d.get("definition_id") or "") == uid:
                                if upd.get("status"):
                                    d["status"] = str(upd["status"])
                                if upd.get("text") is not None:
                                    d["text"] = str(upd["text"])
                    st.definition = _primary_definition(st.definitions, st.definition)
                if isinstance(patch.get("definition_status"), dict):
                    ds = patch["definition_status"]
                    uid = str(ds.get("definition_id") or "")
                    new_st = str(ds.get("status") or "")
                    if uid and new_st:
                        for d in st.definitions:
                            if str(d.get("definition_id") or "") == uid:
                                d["status"] = new_st
                        st.definition = _primary_definition(st.definitions, st.definition)
                if patch.get("alt_labels") is not None:
                    st.alt_labels = [str(x) for x in patch["alt_labels"] if x]
                if isinstance(patch.get("relation"), dict):
                    base = dict(st.relation) if isinstance(st.relation, dict) else {}
                    base.update(
                        {
                            k: v
                            for k, v in patch["relation"].items()
                            if v is not None
                        }
                    )
                    st.relation = base
        elif action == "claim":
            st.status = "under_review"
        elif action == "defer":
            st.status = "deferred"
        elif action == "deprecate":
            st.status = "deprecated"
        elif action == "comment":
            note = {
                "reviewer": str(ev.get("reviewer") or ""),
                "text": str(ev.get("reason") or ev.get("comment") or ""),
                "at": st.updated_at,
            }
            st.comments = [*st.comments, note]
        elif action in SENSE_DECIDE_ACTIONS:
            minted_cid = str(ev.get("concept_id") or "") or None
            child_id = str(ev.get("child_candidate_id") or "") or None
            raw_patch = ev.get("patch")
            patch_ev: dict[str, Any] = raw_patch if isinstance(raw_patch, dict) else {}
            if action == "different_concept":
                # Parent keeps remaining defs; child was materialized as a proposal.
                move_ids = {
                    str(x)
                    for x in (patch_ev.get("definition_ids") or [])
                    if str(x).strip()
                }
                if move_ids:
                    st.definitions = [
                        d
                        for d in st.definitions
                        if str(d.get("definition_id") or "") not in move_ids
                    ]
                    st.definition = _primary_definition(st.definitions, st.definition)
                child_id = child_id or str(patch_ev.get("child_candidate_id") or "") or None
                if child_id and minted_cid:
                    child = states.get(child_id)
                    if child is not None and not child.concept_id:
                        child.concept_id = minted_cid
            st.sense_decisions = [
                *st.sense_decisions,
                {
                    "action": action,
                    "rationale": str(ev.get("rationale") or ev.get("reason") or ""),
                    "reviewer": str(ev.get("reviewer") or ""),
                    "decided_at": st.updated_at,
                    "concept_id": minted_cid,
                    "child_candidate_id": child_id,
                    "patch": patch_ev,
                },
            ]

    return states
