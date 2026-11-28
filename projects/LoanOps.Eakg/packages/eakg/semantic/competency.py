"""Competency-question layer (ADR-036 amendment — Ontology Pipeline governance)."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.semantic.confidence import score_confidence
from packages.eakg.semantic.release import (
    active_version,
    approved_layer_rows,
    get_release,
    register_domain,
)
from packages.eakg.semantic.state import (
    fold_candidates,
    normalize_label,
    quote_hash,
    semantic_repository_id,
    signature,
)

_LLM_SYSTEM = (
    "You draft competency questions for a domain ontology from one SOP section. "
    "Return STRICT JSON list of objects with keys: question, key_terms (list), "
    "quote (verbatim from section). Return [] when nothing useful."
)
_TERM = re.compile(r"[A-Za-z][A-Za-z0-9 /&-]{2,40}")


def _store(arts: AbstractEakgArtifactStore | None) -> AbstractEakgArtifactStore:
    return arts or get_eakg_artifact_store()


def add_competency_question(
    domain: str,
    *,
    question: str,
    sparql: str | None = None,
    expected: str | None = None,
    author: str,
    key_terms: list[str] | None = None,
    arts: AbstractEakgArtifactStore | None = None,
) -> dict[str, Any]:
    q = str(question or "").strip()
    if not q:
        raise ValueError("question required")
    if not str(author or "").strip():
        raise ValueError("author required")
    store = _store(arts)
    store.ensure_schema()
    now = utc_now_iso()
    label = q if len(q) <= 120 else q[:117] + "…"
    sig = signature(domain, "competency_question", label, layer="competency_question")
    terms = [str(t).strip() for t in (key_terms or []) if str(t).strip()]
    if not terms:
        terms = [m.group(0) for m in _TERM.finditer(q)][:8]
    cand = {
        "candidate_id": sig,
        "domain": domain,
        "layer": "competency_question",
        "kind": "competency_question",
        "label": label,
        "pref_label": label,
        "normalized_label": normalize_label(label),
        "signature": sig,
        "status": "proposed",
        "source": "human",
        "proposed_by": str(author).strip(),
        "definition": q,
        "question": q,
        "confidence": score_confidence(
            source="human",
            evidence=[{"page_id": "manual", "quote": q[:120]}],
            grounded=True,
        ),
        "relation": {
            "sparql": sparql or "",
            "expected": expected or "",
            "key_terms": terms,
        },
        "evidence": [
            {
                "page_id": "manual",
                "section_key": "competency",
                "quote": q[:120],
                "quote_hash": quote_hash(q),
            }
        ],
        "created_at": now,
        "updated_at": now,
    }
    repo_id = semantic_repository_id(domain, "competency_question")
    store.append_proposal(repo_id, cand)
    register_domain(store, domain)
    return {"status": "ok", "candidate": cand}


async def suggest_competency_questions(params: dict[str, Any]) -> dict[str, Any]:
    """Grounded LLM suggestions → proposed CQ candidates only."""
    domain = str(params.get("domain") or "").strip()
    if not domain:
        return {"status": "failed", "error": "domain required", "candidates_written": 0}
    dry_run = bool(params.get("dry_run") or False)
    max_sections = int(params.get("max_sections") or 20)
    arts: AbstractEakgArtifactStore = params.get("_arts") or get_eakg_artifact_store()
    arts.ensure_schema()

    from packages.eakg.semantic.sections import load_sop_sections as _load_sections

    sections = _load_sections(arts, None)[:max_sections]
    if not sections:
        return {
            "status": "failed",
            "error": "no_sop_sections",
            "candidates_written": 0,
        }
    if dry_run:
        return {
            "status": "ok",
            "dry_run": True,
            "layer": "competency_question",
            "section_count": len(sections),
            "candidates_written": 0,
        }

    written = 0
    now = utc_now_iso()
    repo_id = semantic_repository_id(domain, "competency_question")
    existing = fold_candidates(
        arts.read_proposals(repo_id),
        arts.read_decisions(),
        domain=domain,
        layer="competency_question",
    )

    try:
        from packages.common.providers.factory import get_chat_provider

        chat = get_chat_provider()
    except Exception:  # noqa: BLE001
        chat = None

    from packages.eakg.semantic.obs_bridge import (
        emit_semantic_audit,
        emit_stage_envelope,
        record_semantic_metric,
        sha256_text,
    )

    llm_calls = 0
    cache_hits = 0
    llm_t0 = time.perf_counter()
    for section in sections:
        items: list[dict[str, Any]] = []
        cache_key = f"cq.cache.{domain}.{section.get('section_hash') or section['section_key']}"
        cached = arts.get_kv(cache_key)
        if isinstance(cached, dict) and isinstance(cached.get("items"), list):
            items = list(cached["items"])
            cache_hits += 1
        elif chat is not None:
            prompt = (
                f"SECTION TITLE: {section['title']}\n\n"
                f"SECTION TEXT:\n{str(section['text'])[:3500]}"
            )
            sec_hash = str(section.get("section_hash") or sha256_text(str(section["text"])))
            try:
                resp = await chat.complete(
                    prompt, system=_LLM_SYSTEM, json_mode=True, max_tokens=1024
                )
                llm_calls += 1
                raw = getattr(resp, "content", "") or "[]"
                raw_str = raw if isinstance(raw, str) else json.dumps(raw)
                emit_semantic_audit(
                    "semantic.llm.egress",
                    {
                        "schema_version": "1",
                        "domain": domain,
                        "layer": "competency_question",
                        "provider": type(chat).__name__,
                        "model": str(getattr(resp, "model", None) or getattr(chat, "model", "")),
                        "prompt_version": "cq-v1",
                        "section_hash": sec_hash,
                        "prompt_char_count": len(prompt),
                        "response_char_count": len(raw_str),
                        "cache": False,
                    },
                )
                parsed = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(parsed, list):
                    items = [x for x in parsed if isinstance(x, dict)]
            except Exception:  # noqa: BLE001
                items = []
            arts.put_kv(cache_key, {"items": items, "cached_at": now})

        section_text = str(section["text"])
        for item in items:
            q = str(item.get("question") or "").strip()
            quote = str(item.get("quote") or "").strip()
            if not q or not quote or quote not in section_text:
                continue
            label = q if len(q) <= 120 else q[:117] + "…"
            sig = signature(
                domain, "competency_question", label, layer="competency_question"
            )
            if sig in existing and existing[sig].status == "rejected":
                continue
            terms = item.get("key_terms") if isinstance(item.get("key_terms"), list) else []
            cand = {
                "candidate_id": sig,
                "domain": domain,
                "layer": "competency_question",
                "kind": "competency_question",
                "label": label,
                "pref_label": label,
                "normalized_label": normalize_label(label),
                "signature": sig,
                "status": "proposed",
                "source": "llm",
                "proposed_by": "llm",
                "definition": q,
                "question": q,
                "confidence": score_confidence(
                    source="llm",
                    evidence=[
                        {
                            "page_id": section["page_id"],
                            "quote": quote[:120],
                        }
                    ],
                    grounded=True,
                ),
                "relation": {
                    "sparql": "",
                    "expected": "",
                    "key_terms": [str(t) for t in (terms or []) if t],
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
            }
            arts.append_proposal(repo_id, cand)
            written += 1

    if llm_calls > 0 or cache_hits > 0:
        emit_stage_envelope(
            "semantic.competency_question.llm_call",
            domain=domain,
            layer="competency_question",
            status="ok",
            duration_ms=round((time.perf_counter() - llm_t0) * 1000.0, 2),
            counts={"calls": llm_calls, "cache_hits": cache_hits, "output": written},
            versions={"prompt_version": "cq-v1"},
        )
        if llm_calls > 0:
            record_semantic_metric(
                "semantic.llm.calls",
                float(llm_calls),
                unit="1",
                attributes={
                    "stage_id": "semantic.competency_question.llm_call",
                    "domain": domain,
                    "layer": "competency_question",
                    "status": "ok",
                },
            )

    register_domain(arts, domain)
    return {
        "status": "ok",
        "dry_run": False,
        "layer": "competency_question",
        "domain": domain,
        "section_count": len(sections),
        "candidates_written": written,
    }


def _concept_labels(release: dict[str, Any]) -> set[str]:
    labels: set[str] = set()
    for c in release.get("candidates") or []:
        if isinstance(c, dict):
            labels.add(normalize_label(str(c.get("pref_label") or c.get("label") or "")))
    layers = release.get("layers")
    if isinstance(layers, dict):
        for rows in layers.values():
            if not isinstance(rows, list):
                continue
            for c in rows:
                if isinstance(c, dict):
                    labels.add(
                        normalize_label(str(c.get("pref_label") or c.get("label") or ""))
                    )
    labels.discard("")
    return labels


async def evaluate_competency_questions(
    domain: str,
    *,
    version: str | None = None,
    arts: AbstractEakgArtifactStore | None = None,
) -> dict[str, Any]:
    store = _store(arts)
    ver = version or active_version(store, domain)
    if not ver:
        return {"status": "failed", "error": "no_active_release", "results": []}
    release = get_release(store, domain, ver) or {}
    turtle = str(release.get("turtle") or "")
    labels = _concept_labels(release)
    rows = approved_layer_rows(store, domain, "competency_question")
    if not rows:
        # Also pull from release pack.
        layers_raw = release.get("layers")
        layers: dict[str, Any] = layers_raw if isinstance(layers_raw, dict) else {}
        cq_pack = layers.get("competency_question")
        rows = list(cq_pack) if isinstance(cq_pack, list) else []

    results: list[dict[str, Any]] = []
    graph = None
    if turtle:
        try:
            from rdflib import Graph

            graph = Graph()
            graph.parse(data=turtle, format="turtle")
        except Exception:  # noqa: BLE001
            graph = None

    passed = 0
    for cq in rows:
        if not isinstance(cq, dict):
            continue
        q = str(cq.get("definition") or cq.get("question") or cq.get("label") or "")
        rel_obj = cq.get("relation")
        rel: dict[str, Any] = rel_obj if isinstance(rel_obj, dict) else {}
        sparql = str(rel.get("sparql") or "")
        key_terms = [str(t) for t in (rel.get("key_terms") or []) if t]
        status = "fail"
        detail = ""
        mode = "coverage"
        row_count = 0
        matched_nodes: list[str] = []
        if sparql and graph is not None:
            mode = "sparql"
            try:
                qres = graph.query(sparql)
                # ASK → bool; SELECT → rows
                if hasattr(qres, "askAnswer"):
                    ok = bool(qres.askAnswer)
                    row_count = 1 if ok else 0
                else:
                    rows_out: list[Any] = [r for r in qres]
                    row_count = len(rows_out)
                    ok = row_count > 0
                    for row in rows_out[:20]:
                        vals: list[Any]
                        try:
                            vals = [cell for cell in row]
                        except TypeError:
                            vals = [row]
                        for v in vals:
                            text = str(getattr(v, "value", None) or v).strip()
                            if text and text not in matched_nodes:
                                matched_nodes.append(text)
                            if len(matched_nodes) >= 20:
                                break
                        if len(matched_nodes) >= 20:
                            break
                status = "pass" if ok else "fail"
                detail = f"sparql:rows={row_count}"
            except Exception as exc:  # noqa: BLE001
                status = "fail"
                detail = f"sparql_error:{exc}"[:200]
        else:
            # Coverage fallback: key terms (or tokens from question) in pack.
            terms = key_terms or [m.group(0) for m in _TERM.finditer(q)][:6]
            hit_terms = [t for t in terms if normalize_label(t) in labels]
            hits = len(hit_terms)
            matched_nodes = hit_terms[:20]
            row_count = hits
            status = "pass" if terms and hits >= max(1, len(terms) // 2) else "fail"
            detail = f"coverage:{hits}/{len(terms)}"
        if status == "pass":
            passed += 1
        results.append(
            {
                "candidate_id": cq.get("candidate_id") or cq.get("signature"),
                "question": q,
                "status": status,
                "detail": detail,
                "mode": mode,
                "row_count": row_count,
                "matched_nodes": matched_nodes,
                "sparql": sparql,
            }
        )

    rate = (passed / len(results)) if results else 1.0
    return {
        "status": "ok",
        "domain": domain,
        "version": ver,
        "passed": passed,
        "total": len(results),
        "pass_rate": round(rate, 4),
        "results": results,
    }
