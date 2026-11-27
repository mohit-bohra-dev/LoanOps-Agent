"""Remap vocabulary signatures after identifier-aware normalize_label v2."""

from __future__ import annotations

from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore
from packages.eakg.models import utc_now_iso
from packages.eakg.semantic.state import (
    normalize_label,
    normalize_label_v1,
    semantic_repository_id,
    signature,
)


def _remap_key(domain: str) -> str:
    return f"semantic.signature_remap.{domain}"


def legacy_signature(domain: str, kind: str, label: str, *, layer: str = "vocabulary") -> str:
    """Signature as computed with pre-v2 normalize (for migration lookup)."""
    import hashlib

    norm = normalize_label_v1(label)
    blob = f"{domain}|{layer}|{kind}|{norm}".encode()
    if layer == "ontology":
        blob = f"{domain}|{kind}|{norm}".encode()
    return hashlib.sha256(blob).hexdigest()


def migrate_domain_signatures(
    arts: AbstractEakgArtifactStore,
    domain: str,
    *,
    layer: str = "vocabulary",
) -> dict[str, Any]:
    """Write old→new signature remap; flag conflicts when two olds collide."""
    arts.ensure_schema()
    repo = semantic_repository_id(domain, layer)
    proposals = arts.read_proposals(repo)
    remap: dict[str, str] = {}
    conflicts: list[dict[str, Any]] = []
    new_to_olds: dict[str, list[str]] = {}

    for row in proposals:
        if not isinstance(row, dict):
            continue
        label = str(row.get("label") or row.get("pref_label") or "")
        kind = str(row.get("kind") or "concept")
        old = str(row.get("signature") or row.get("candidate_id") or "")
        if not label or not old:
            continue
        # Recompute what v1 would have been from stored normalized_label if present.
        stored_norm = str(row.get("normalized_label") or "")
        v1_from_label = normalize_label_v1(label)
        # If stored norm already equals v2, skip.
        v2 = normalize_label(label)
        new_sig = signature(domain, kind, label, layer=layer)
        if old == new_sig and stored_norm == v2:
            continue
        # Prefer mapping from actual stored signature id.
        remap[old] = new_sig
        new_to_olds.setdefault(new_sig, []).append(old)
        # Also map theoretical v1 digest if different.
        import hashlib

        v1_sig = hashlib.sha256(f"{domain}|{layer}|{kind}|{v1_from_label}".encode()).hexdigest()
        if v1_sig != new_sig:
            remap[v1_sig] = new_sig
            new_to_olds.setdefault(new_sig, []).append(v1_sig)

    for new_sig, olds in new_to_olds.items():
        uniq = sorted(set(olds))
        if len(uniq) > 1:
            conflicts.append({"new_signature": new_sig, "old_signatures": uniq})

    payload = {
        "domain": domain,
        "layer": layer,
        "updated_at": utc_now_iso(),
        "remap": remap,
        "conflicts": conflicts,
    }
    arts.put_kv(_remap_key(domain), payload)
    return {"status": "ok", "remap_count": len(remap), "conflict_count": len(conflicts)}


def resolve_candidate_id(
    arts: AbstractEakgArtifactStore, domain: str, candidate_id: str
) -> str:
    """Follow remap table; identity if absent."""
    blob = arts.get_kv(_remap_key(domain))
    if not isinstance(blob, dict):
        return candidate_id
    remap = blob.get("remap")
    if not isinstance(remap, dict):
        return candidate_id
    return str(remap.get(candidate_id) or candidate_id)
