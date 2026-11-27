"""Roslyn/OpenAPI identifiers as vocabulary evidence (P4).

Reads a steward/pipeline-supplied index at
``semantic.structured_index.{domain}``::

    {"symbols":[{"name":"EscrowDeficiency","source_type":"roslyn_symbol",
                 "source_id":"Acme.Loan.EscrowDeficiency","repository_id":"acme",
                 "locator":{"symbol_fqn":"...","file":"...","line":1},
                 "kind":"type"}, ...],
     "enums":[{"name":"ShortageStatus","values":["Open","Cured"], ...}]}

Match → corroborating evidence + hidden_label on existing fold.
Unmatched → optional preferred-term candidates when pack non-empty and score/cap allow.
"""

from __future__ import annotations

import re
from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore
from packages.eakg.models import utc_now_iso
from packages.eakg.semantic.state import (
    normalize_label,
    quote_hash,
    semantic_repository_id,
    signature,
)
from packages.eakg.semantic.termhood import CorpusStats, apply_queue_cap, score_candidates

_BOILERPLATE = re.compile(
    r"^(get|set|to|from|is|has|with|and|or|the|dto|entity|model|base|test|"
    r"mock|fixture|controller|service|repository|handler|request|response|"
    r"exception|error|args|kwargs|http|json|xml|string|int|bool|list|dict)$",
    re.I,
)


def _index_key(domain: str) -> str:
    return f"semantic.structured_index.{domain}"


def is_boilerplate(name: str) -> bool:
    norm = normalize_label(name)
    if not norm or len(norm) < 3:
        return True
    toks = norm.split()
    if all(_BOILERPLATE.match(t) for t in toks):
        return True
    if name.endswith("Tests") or name.endswith("Test") or "/test/" in name.lower():
        return True
    if name.startswith("I") and len(name) > 1 and name[1].isupper() and "Interface" in name:
        return False  # domain interfaces ok
    return bool(re.search(r"\b(Generated|Designer|AssemblyInfo)\b", name))


def _load_index(arts: AbstractEakgArtifactStore, domain: str) -> dict[str, Any]:
    raw = arts.get_kv(_index_key(domain))
    return raw if isinstance(raw, dict) else {}


def _make_evidence(sym: dict[str, Any]) -> dict[str, Any]:
    name = str(sym.get("name") or "")
    source_type = str(sym.get("source_type") or "roslyn_symbol")
    source_id = str(sym.get("source_id") or name)
    loc = sym.get("locator") if isinstance(sym.get("locator"), dict) else {}
    return {
        "source_type": source_type,
        "source_id": source_id,
        "source_version": str(sym.get("source_version") or ""),
        "locator": loc,
        "quote": name,
        "quote_hash": quote_hash(name),
        "stale": False,
    }


def _repo_allowed(sym: dict[str, Any], repository_ids: list[str] | None) -> bool:
    if not repository_ids:
        return True
    rid = str(sym.get("repository_id") or "")
    return rid in repository_ids


async def run_structured_corroboration(params: dict[str, Any]) -> dict[str, Any]:
    domain = str(params.get("domain") or "").strip()
    if not domain:
        return {"status": "failed", "error": "domain required", "corroborated": 0}

    arts: AbstractEakgArtifactStore = params["_arts"]
    repository_ids = params.get("repository_ids")
    repo_list = (
        [str(x) for x in repository_ids]
        if isinstance(repository_ids, list) and repository_ids
        else None
    )
    # FR-017: optional prefix rule on repository_id
    rule = str(params.get("domain_source_rule") or "").strip()
    queue_cap = int(params.get("queue_cap") or 200)
    allow_unmatched = bool(params.get("allow_unmatched_structured") or False)
    dry_run = bool(params.get("dry_run") or False)

    index = _load_index(arts, domain)
    symbols = [s for s in (index.get("symbols") or []) if isinstance(s, dict)]
    enums = [e for e in (index.get("enums") or []) if isinstance(e, dict)]

    from packages.eakg.semantic.state import fold_candidates

    existing = fold_candidates(
        arts.read_proposals(semantic_repository_id(domain, "vocabulary")),
        arts.read_decisions(),
        domain=domain,
        layer="vocabulary",
    )
    by_norm = {s.normalized_label: s for s in existing.values() if s.normalized_label}
    pack_nonempty = any(s.status == "approved" for s in existing.values())

    corroborated = 0
    unmatched_buf: list[dict[str, Any]] = []
    hidden_writes = 0

    for sym in symbols:
        name = str(sym.get("name") or "")
        if not name or is_boilerplate(name):
            continue
        if not _repo_allowed(sym, repo_list):
            continue
        if rule and not str(sym.get("repository_id") or "").startswith(rule):
            continue
        norm = normalize_label(name)
        hit = by_norm.get(norm)
        ev = _make_evidence(sym)
        if hit is not None:
            # Propose a modify-style proposal carrying hidden label + evidence.
            now = utc_now_iso()
            prop = {
                "candidate_id": hit.candidate_id,
                "domain": domain,
                "layer": "vocabulary",
                "kind": hit.kind,
                "label": hit.label,
                "pref_label": hit.pref_label or hit.label,
                "alt_labels": list(hit.alt_labels),
                "hidden_labels": sorted(set([*hit.hidden_labels, name])),
                "definition": hit.definition,
                "normalized_label": hit.normalized_label,
                "signature": hit.signature,
                "status": "proposed",
                "source": "structured",
                "proposed_by": "structured",
                "evidence": [ev],
                "created_at": now,
                "updated_at": now,
            }
            if not dry_run:
                arts.append_proposal(semantic_repository_id(domain, "vocabulary"), prop)
            corroborated += 1
            hidden_writes += 1
        elif allow_unmatched and pack_nonempty:
            sig = signature(domain, "concept", name, layer="vocabulary")
            now = utc_now_iso()
            unmatched_buf.append(
                {
                    "candidate_id": sig,
                    "domain": domain,
                    "layer": "vocabulary",
                    "kind": "concept",
                    "label": name,
                    "pref_label": name,
                    "alt_labels": [],
                    "hidden_labels": [],
                    "definition": "",
                    "normalized_label": norm,
                    "signature": sig,
                    "status": "proposed",
                    "source": "structured",
                    "proposed_by": "structured",
                    "evidence": [ev],
                    "duplicate_of_suggestions": [],
                    "created_at": now,
                    "updated_at": now,
                }
            )

    written_unmatched = 0
    if unmatched_buf:
        stats = CorpusStats()
        for c in unmatched_buf:
            stats.add_document(str(c["label"]), in_domain=True)
        score_candidates(unmatched_buf, corpus_stats=stats)
        kept = apply_queue_cap(unmatched_buf, queue_cap=queue_cap)
        if not dry_run:
            for c in kept:
                arts.append_proposal(semantic_repository_id(domain, "vocabulary"), c)
        written_unmatched = len(kept)

    allowed_written = 0
    meta_repo = semantic_repository_id(domain, "metadata_schema")
    for en in enums:
        if not _repo_allowed(en, repo_list):
            continue
        values = en.get("values") if isinstance(en.get("values"), list) else []
        enum_name = str(en.get("name") or "enum")
        for val in values:
            label = str(val)
            if not label or is_boilerplate(label):
                continue
            sig = signature(domain, "allowed_value", f"{enum_name}:{label}", layer="metadata_schema")
            now = utc_now_iso()
            prop = {
                "candidate_id": sig,
                "domain": domain,
                "layer": "metadata_schema",
                "kind": "allowed_value",
                "label": label,
                "pref_label": label,
                "alt_labels": [],
                "hidden_labels": [],
                "definition": f"Enum member of {enum_name}",
                "normalized_label": normalize_label(label),
                "signature": sig,
                "status": "proposed",
                "source": "structured",
                "proposed_by": "structured",
                "evidence": [_make_evidence({**en, "name": label, "source_type": "openapi_schema"})],
                "relation": {"enum": enum_name},
                "created_at": now,
                "updated_at": now,
            }
            if not dry_run:
                arts.append_proposal(meta_repo, prop)
            allowed_written += 1

    return {
        "status": "ok",
        "dry_run": dry_run,
        "corroborated": corroborated,
        "hidden_label_writes": hidden_writes,
        "unmatched_written": written_unmatched,
        "allowed_values_written": allowed_written,
        "pack_nonempty": pack_nonempty,
        "symbols_seen": len(symbols),
    }
