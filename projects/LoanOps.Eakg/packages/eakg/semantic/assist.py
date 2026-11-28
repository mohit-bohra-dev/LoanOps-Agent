"""AI-assisted semantic engineering — suggestions only, never publish (ADR-036)."""

from __future__ import annotations

import json
import time
from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.semantic.confidence import score_confidence
from packages.eakg.semantic.release import rebuild, register_domain
from packages.eakg.semantic.state import (
    normalize_label,
    quote_hash,
    semantic_repository_id,
    signature,
)

_LLM_SYSTEM = (
    "You find gaps in a controlled vocabulary and taxonomy for one SOP section. "
    "Return STRICT JSON object with keys: terms (list of {pref_label, definition, quote}), "
    "hierarchy (list of {subject, predicate, object, quote}), notes (list of strings). "
    "quote MUST be verbatim from the section. Return empty lists when nothing found."
)


def _store(arts: AbstractEakgArtifactStore | None) -> AbstractEakgArtifactStore:
    return arts or get_eakg_artifact_store()


def structural_findings(
    domain: str, *, arts: AbstractEakgArtifactStore | None = None
) -> list[dict[str, Any]]:
    store = _store(arts)
    findings: list[dict[str, Any]] = []
    vocab = [
        s
        for s in rebuild(store, domain, layer="vocabulary").values()
        if s.status in {"approved", "modified", "proposed"}
    ]
    taxo = [
        s
        for s in rebuild(store, domain, layer="taxonomy").values()
        if s.status in {"approved", "modified", "proposed"}
    ]
    onto = [
        s
        for s in rebuild(store, domain, layer="ontology").values()
        if s.status in {"approved", "modified", "proposed"}
    ]

    # Missing definitions
    for s in vocab:
        if s.status in {"approved", "modified"} and not (s.definition or "").strip():
            findings.append(
                {
                    "kind": "missing_definition",
                    "severity": "warn",
                    "candidate_id": s.candidate_id,
                    "label": s.label,
                    "detail": "approved concept has empty definition",
                }
            )

    # Homonyms / ambiguity
    by_norm: dict[str, list[Any]] = {}
    for s in vocab:
        by_norm.setdefault(normalize_label(s.pref_label or s.label), []).append(s)
    for norm, rows in by_norm.items():
        defs = {str(r.definition or "").strip().lower() for r in rows}
        defs.discard("")
        if len(defs) >= 2:
            findings.append(
                {
                    "kind": "homonym",
                    "severity": "warn",
                    "label": norm,
                    "detail": f"{len(rows)} senses / {len(defs)} definitions",
                    "candidate_ids": [r.candidate_id for r in rows],
                }
            )

    # Orphans
    parents: set[str] = set()
    for t in taxo:
        rel = t.relation or {}
        if str(rel.get("predicate") or t.kind) == "broader":
            parents.add(str(rel.get("subject_id") or ""))
        elif str(rel.get("predicate") or t.kind) == "narrower":
            parents.add(str(rel.get("object_id") or ""))
    if len(vocab) > 1:
        for s in vocab:
            if s.status not in {"approved", "modified"}:
                continue
            n = normalize_label(s.pref_label or s.label)
            if n and n not in parents:
                findings.append(
                    {
                        "kind": "orphan_concept",
                        "severity": "info",
                        "candidate_id": s.candidate_id,
                        "label": s.label,
                        "detail": "no taxonomy parent edge",
                    }
                )

    # Properties missing domain/range
    for s in onto:
        if s.kind not in {"object_property", "data_property", "relationship"}:
            continue
        rel = s.relation or {}
        if not rel.get("domain") or not rel.get("range"):
            findings.append(
                {
                    "kind": "property_incomplete",
                    "severity": "warn",
                    "candidate_id": s.candidate_id,
                    "label": s.label,
                    "detail": "missing domain and/or range",
                }
            )

    return findings


async def run_semantic_assist(params: dict[str, Any]) -> dict[str, Any]:
    """Analyze gaps; write proposed candidates only. Never decide/publish."""
    domain = str(params.get("domain") or "").strip()
    if not domain:
        return {"status": "failed", "error": "domain required"}
    dry_run = bool(params.get("dry_run") or False)
    arts: AbstractEakgArtifactStore = params.get("_arts") or get_eakg_artifact_store()
    arts.ensure_schema()

    findings = structural_findings(domain, arts=arts)
    proposals_written = 0
    hierarchy_skipped = 0
    now = utc_now_iso()

    from packages.eakg.semantic.release import approved_layer_rows
    from packages.eakg.semantic.sections import load_sop_sections as _load_sections

    approved_norms = {
        normalize_label(str(v.get("pref_label") or v.get("label") or ""))
        for v in approved_layer_rows(arts, domain, "vocabulary")
    }
    approved_norms.discard("")

    sections = _load_sections(arts, None)[: int(params.get("max_sections") or 15)]

    if not dry_run:
        try:
            from packages.common.providers.factory import get_chat_provider

            chat = get_chat_provider()
        except Exception:  # noqa: BLE001
            chat = None

        vocab_repo = semantic_repository_id(domain, "vocabulary")
        taxo_repo = semantic_repository_id(domain, "taxonomy")
        llm_calls = 0
        llm_t0 = time.perf_counter()
        from packages.eakg.semantic.obs_bridge import (
            emit_semantic_audit,
            emit_stage_envelope,
            record_semantic_metric,
            sha256_text,
        )

        for section in sections:
            if chat is None:
                break
            prompt = (
                f"SECTION TITLE: {section['title']}\n\n"
                f"SECTION TEXT:\n{str(section['text'])[:3500]}"
            )
            sec_hash = str(section.get("section_hash") or sha256_text(str(section["text"])))
            try:
                resp = await chat.complete(
                    prompt, system=_LLM_SYSTEM, json_mode=True, max_tokens=1200
                )
                llm_calls += 1
                raw = getattr(resp, "content", "") or "{}"
                raw_str = raw if isinstance(raw, str) else json.dumps(raw)
                emit_semantic_audit(
                    "semantic.llm.egress",
                    {
                        "schema_version": "1",
                        "domain": domain,
                        "layer": "assist",
                        "provider": type(chat).__name__,
                        "model": str(getattr(resp, "model", None) or getattr(chat, "model", "")),
                        "prompt_version": "assist-v1",
                        "section_hash": sec_hash,
                        "prompt_char_count": len(prompt),
                        "response_char_count": len(raw_str),
                        "cache": False,
                    },
                )
                parsed = json.loads(raw) if isinstance(raw, str) else raw
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(parsed, dict):
                continue
            section_text = str(section["text"])

            for term in parsed.get("terms") or []:
                if not isinstance(term, dict):
                    continue
                pref = str(term.get("pref_label") or "").strip()
                quote = str(term.get("quote") or "").strip()
                if not pref or not quote or quote not in section_text:
                    continue
                sig = signature(domain, "concept", pref, layer="vocabulary")
                arts.append_proposal(
                    vocab_repo,
                    {
                        "candidate_id": sig,
                        "domain": domain,
                        "layer": "vocabulary",
                        "kind": "concept",
                        "label": pref,
                        "pref_label": pref,
                        "normalized_label": normalize_label(pref),
                        "signature": sig,
                        "status": "proposed",
                        "source": "assist",
                        "proposed_by": "llm",
                        "definition": str(term.get("definition") or ""),
                        "confidence": score_confidence(
                            source="llm",
                            evidence=[
                                {"page_id": section["page_id"], "quote": quote[:120]}
                            ],
                            grounded=True,
                        ),
                        "evidence": [
                            {
                                "page_id": section["page_id"],
                                "section_key": section["section_key"],
                                "quote": quote[:120],
                                "quote_hash": quote_hash(quote),
                            }
                        ],
                        "created_at": now,
                        "updated_at": now,
                    },
                )
                proposals_written += 1

            for edge in parsed.get("hierarchy") or []:
                if not isinstance(edge, dict):
                    continue
                subj = normalize_label(str(edge.get("subject") or ""))
                obj = normalize_label(str(edge.get("object") or ""))
                pred = str(edge.get("predicate") or "broader").strip()
                quote = str(edge.get("quote") or "").strip()
                if not subj or not obj or not quote or quote not in section_text:
                    continue
                # Match taxonomy discovery: both ends must be approved vocabulary.
                if subj not in approved_norms or obj not in approved_norms:
                    hierarchy_skipped += 1
                    continue
                if pred not in {"broader", "narrower"}:
                    pred = "broader"
                label = f"{subj} {pred} {obj}"
                sig = signature(domain, pred, label, layer="taxonomy")
                arts.append_proposal(
                    taxo_repo,
                    {
                        "candidate_id": sig,
                        "domain": domain,
                        "layer": "taxonomy",
                        "kind": pred,
                        "label": label,
                        "pref_label": label,
                        "normalized_label": normalize_label(label),
                        "signature": sig,
                        "status": "proposed",
                        "source": "llm",
                        "proposed_by": "llm",
                        "confidence": score_confidence(
                            source="llm",
                            evidence=[
                                {"page_id": section["page_id"], "quote": quote[:120]}
                            ],
                            grounded=True,
                        ),
                        "relation": {
                            "subject_id": subj,
                            "predicate": pred,
                            "object_id": obj,
                        },
                        "evidence": [
                            {
                                "page_id": section["page_id"],
                                "section_key": section["section_key"],
                                "quote": quote[:120],
                                "quote_hash": quote_hash(quote),
                            }
                        ],
                        "created_at": now,
                        "updated_at": now,
                    },
                )
                proposals_written += 1

            for note in parsed.get("notes") or []:
                if isinstance(note, str) and note.strip():
                    findings.append(
                        {
                            "kind": "llm_note",
                            "severity": "info",
                            "detail": note.strip()[:400],
                            "page_id": section["page_id"],
                        }
                    )

        if llm_calls > 0:
            emit_stage_envelope(
                "semantic.assist.llm_call",
                domain=domain,
                layer="assist",
                status="ok",
                duration_ms=round((time.perf_counter() - llm_t0) * 1000.0, 2),
                counts={"calls": llm_calls, "cache_hits": 0, "output": proposals_written},
                versions={"prompt_version": "assist-v1"},
            )
            record_semantic_metric(
                "semantic.llm.calls",
                float(llm_calls),
                unit="1",
                attributes={
                    "stage_id": "semantic.assist.llm_call",
                    "domain": domain,
                    "layer": "assist",
                    "status": "ok",
                },
            )

    report = {
        "status": "ok",
        "domain": domain,
        "dry_run": dry_run,
        "findings": findings,
        "findings_count": len(findings),
        "proposals_written": proposals_written,
        "hierarchy_skipped_unapproved": hierarchy_skipped,
        "approved_vocab_count": len(approved_norms),
        "never_publishes": True,
        "checked_at": now,
    }
    arts.put_kv(f"semantic.assist.{domain}", report)
    register_domain(arts, domain)
    return report
