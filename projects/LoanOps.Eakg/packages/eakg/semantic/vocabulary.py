"""Controlled vocabulary discovery (ADR-036 Stage 1)."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from packages.common.providers.factory import get_chat_provider, get_embedding_provider
from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.semantic.confidence import score_confidence
from packages.eakg.semantic.release import register_domain
from packages.eakg.semantic.state import (
    fold_candidates,
    normalize_label,
    quote_hash,
    semantic_repository_id,
    signature,
)

_HEADING = re.compile(r"^#{1,4}\s+(.+?)\s*#*\s*$")
_DEFN = re.compile(r"^\*{0,2}([A-Z][\w /&-]{2,60}?)\*{0,2}\s*[:\u2014-]\s+(.{8,})$")
_ACRONYM = re.compile(
    r"\b([A-Z][A-Za-z0-9 /&-]{2,60}?)\s+\(([A-Z]{2,12})\)\b"
)
_BOLD_TERM = re.compile(r"\*\*([A-Z][\w /&-]{2,60}?)\*\*")
_MAX_LABEL = 120

_LLM_SYSTEM = (
    "You extract controlled-vocabulary terms from one SOP section. "
    "Return STRICT JSON list of objects with keys: pref_label, alt_labels "
    "(list), definition, quote. quote MUST be copied verbatim from the section. "
    "Return [] when nothing is extractable."
)


def _clip(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    return cleaned if len(cleaned) <= _MAX_LABEL else cleaned[: _MAX_LABEL - 1].rstrip() + "…"


def _section_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _split_sections(page_id: str, body: str) -> list[dict[str, Any]]:
    lines = body.splitlines()
    sections: list[dict[str, Any]] = []
    current_title = "_preamble"
    buf: list[str] = []

    def _flush() -> None:
        text = "\n".join(buf).strip()
        if not text:
            return
        slug = normalize_label(current_title).replace(" ", "-") or "preamble"
        sections.append(
            {
                "page_id": page_id,
                "title": current_title,
                "section_key": f"{page_id}#{slug}",
                "text": text,
                "section_hash": _section_hash(f"{current_title}\n{text}"),
            }
        )

    for line in lines:
        m = _HEADING.match(line.strip())
        if m:
            _flush()
            current_title = m.group(1).strip()
            buf = []
        else:
            buf.append(line)
    _flush()
    return sections


def _make_vocab_candidate(
    domain: str,
    *,
    label: str,
    section: dict[str, Any],
    quote: str,
    source: str,
    pref_label: str | None = None,
    alt_labels: list[str] | None = None,
    definition: str = "",
    kind: str = "concept",
    ambiguous: bool = False,
) -> dict[str, Any]:
    label = _clip(label)
    pref = _clip(pref_label or label)
    sig = signature(domain, kind, pref, layer="vocabulary")
    now = utc_now_iso()
    evidence = [
        {
            "page_id": section["page_id"],
            "section_key": section["section_key"],
            "quote": _clip(quote),
            "quote_hash": quote_hash(quote),
        }
    ]
    conf = score_confidence(
        source=source, evidence=evidence, ambiguous=ambiguous, grounded=True
    )
    return {
        "candidate_id": sig,
        "domain": domain,
        "layer": "vocabulary",
        "kind": kind,
        "label": pref,
        "pref_label": pref,
        "alt_labels": [_clip(a) for a in (alt_labels or []) if a],
        "hidden_labels": [],
        "definition": definition.strip(),
        "normalized_label": normalize_label(pref),
        "signature": sig,
        "status": "proposed",
        "source": source,
        "proposed_by": "llm" if source == "llm" else "structural",
        "confidence": conf,
        "ambiguous": ambiguous,
        "evidence": evidence,
        "duplicate_of_suggestions": [],
        "created_at": now,
        "updated_at": now,
    }


def _structural(domain: str, section: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    title = str(section["title"])
    text = str(section["text"])
    if title and title != "_preamble" and len(title) >= 3:
        out.append(
            _make_vocab_candidate(
                domain, label=title, section=section, quote=title, source="structural"
            )
        )
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        dm = _DEFN.match(line)
        if dm:
            out.append(
                _make_vocab_candidate(
                    domain,
                    label=dm.group(1),
                    definition=dm.group(2).strip(),
                    section=section,
                    quote=line,
                    source="structural",
                )
            )
        for am in _ACRONYM.finditer(line):
            out.append(
                _make_vocab_candidate(
                    domain,
                    label=am.group(1),
                    alt_labels=[am.group(2)],
                    kind="acronym",
                    section=section,
                    quote=am.group(0),
                    source="structural",
                )
            )
        for bm in _BOLD_TERM.finditer(line):
            out.append(
                _make_vocab_candidate(
                    domain,
                    label=bm.group(1),
                    section=section,
                    quote=bm.group(1),
                    source="structural",
                )
            )
    return out


def _parse_llm_json(content: str) -> list[dict[str, Any]]:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?|\n?```$", "", text).strip()
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001
        return []
    if isinstance(data, dict):
        data = data.get("items") or data.get("candidates") or []
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


async def _llm_pass(
    domain: str, section: dict[str, Any], arts: AbstractEakgArtifactStore
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Return (candidates, stats) with llm_attempted / kept / failed / dropped_ungrounded."""
    stats = {
        "llm_attempted": 0,
        "llm_failed": 0,
        "llm_cache_hit": 0,
        "llm_raw_items": 0,
        "llm_kept": 0,
        "llm_dropped_ungrounded": 0,
    }
    cache_key = f"semantic.vocab_cache.{section['section_hash']}"
    cached = arts.get_kv(cache_key)
    if isinstance(cached, dict) and isinstance(cached.get("items"), list):
        items = cached["items"]
        stats["llm_cache_hit"] = 1
    else:
        stats["llm_attempted"] = 1
        prompt = f"SECTION TITLE: {section['title']}\n\nSECTION TEXT:\n{section['text'][:4000]}"
        try:
            chat = get_chat_provider()
            resp = await chat.complete(
                prompt, system=_LLM_SYSTEM, json_mode=True, max_tokens=1024
            )
            items = _parse_llm_json(resp.content)
        except Exception:  # noqa: BLE001 — SSO/LLM unavailable → structural-only
            items = []
            stats["llm_failed"] = 1
        arts.put_kv(cache_key, {"items": items, "cached_at": utc_now_iso()})

    stats["llm_raw_items"] = len(items) if isinstance(items, list) else 0
    out: list[dict[str, Any]] = []
    section_text = str(section["text"])
    for item in items:
        pref = str(item.get("pref_label") or item.get("label") or "")
        quote = str(item.get("quote") or "")
        if not pref or not quote or quote not in section_text:
            stats["llm_dropped_ungrounded"] += 1
            continue
        alts = item.get("alt_labels") if isinstance(item.get("alt_labels"), list) else []
        out.append(
            _make_vocab_candidate(
                domain,
                label=pref,
                alt_labels=[str(a) for a in alts],
                definition=str(item.get("definition") or ""),
                section=section,
                quote=quote,
                source="llm",
            )
        )
        stats["llm_kept"] += 1
    return out, stats


def _flag_ambiguity(candidates: list[dict[str, Any]]) -> None:
    """Mark labels that appear with divergent definitions across pages."""
    by_norm: dict[str, list[dict[str, Any]]] = {}
    for c in candidates:
        by_norm.setdefault(str(c["normalized_label"]), []).append(c)
    for rows in by_norm.values():
        defs = {str(r.get("definition") or "").strip().lower() for r in rows}
        defs.discard("")
        pages = {
            str(e.get("page_id") or "")
            for r in rows
            for e in (r.get("evidence") or [])
            if isinstance(e, dict)
        }
        if len(defs) >= 2 and len(pages) >= 2:
            for r in rows:
                r["ambiguous"] = True
                r["confidence"] = score_confidence(
                    source=str(r.get("source") or "structural"),
                    evidence=list(r.get("evidence") or []),
                    ambiguous=True,
                    grounded=True,
                )


async def _duplicate_suggestions(candidates: list[dict[str, Any]], threshold: float) -> None:
    if len(candidates) < 2:
        return
    try:
        embedder = get_embedding_provider()
        vectors: list[list[float]] = []
        for c in candidates:
            emb = await embedder.embed(str(c["label"]))
            vectors.append(list(emb.vector))
    except Exception:  # noqa: BLE001
        return

    def _cos(a: list[float], b: list[float]) -> float:
        if not a or not b or len(a) != len(b):
            return 0.0
        import math

        dot = sum(x * y for x, y in zip(a, b, strict=False))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return dot / (na * nb) if na and nb else 0.0

    n = len(candidates)
    for i in range(n):
        suggestions = list(candidates[i].get("duplicate_of_suggestions") or [])
        for j in range(i + 1, n):
            score = _cos(vectors[i], vectors[j])
            if score >= threshold:
                suggestions.append(
                    {
                        "candidate_id": candidates[j]["candidate_id"],
                        "label": candidates[j]["label"],
                        "score": round(score, 4),
                        "reason": "embedding_similarity",
                        "requires_review": True,
                    }
                )
        candidates[i]["duplicate_of_suggestions"] = suggestions


def _load_sections(
    arts: AbstractEakgArtifactStore, space_keys: list[str] | None
) -> list[dict[str, Any]]:
    manifest = arts.get_kv("docs.crawl_manifest")
    if not isinstance(manifest, dict):
        return []
    pages = manifest.get("pages")
    if not isinstance(pages, dict):
        return []
    sections: list[dict[str, Any]] = []
    for page_id, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        if space_keys and str(entry.get("space_key") or "") not in space_keys:
            continue
        path = str(entry.get("path") or "")
        if not path:
            continue
        body = arts.get_sop_page(path)
        if not body:
            continue
        sections.extend(_split_sections(str(page_id), body))
    return sections


async def run_vocabulary_discovery(params: dict[str, Any]) -> dict[str, Any]:
    domain = str(params.get("domain") or "").strip()
    if not domain:
        return {"status": "failed", "error": "domain required", "candidates_written": 0}

    space_keys_raw = params.get("space_keys")
    space_keys = (
        [str(s) for s in space_keys_raw]
        if isinstance(space_keys_raw, list) and space_keys_raw
        else None
    )
    max_sections = int(params.get("max_sections") or 50)
    similarity_threshold = float(params.get("similarity_threshold") or 0.82)
    dry_run = bool(params.get("dry_run") or False)
    force = bool(params.get("force") or False)

    arts: AbstractEakgArtifactStore = params.get("_arts") or get_eakg_artifact_store()
    arts.ensure_schema()
    sections = _load_sections(arts, space_keys)[:max_sections]
    if not sections:
        return {
            "status": "failed",
            "error": "no_sop_sections: run crawl_confluence_spaces first",
            "candidates_written": 0,
            "dry_run": dry_run,
        }

    if dry_run:
        est = sum(len(str(s["text"])) for s in sections) // 4
        return {
            "status": "ok",
            "dry_run": True,
            "layer": "vocabulary",
            "section_count": len(sections),
            "estimated_tokens": est,
            "candidates_written": 0,
        }

    candidates: list[dict[str, Any]] = []
    llm_stats = {
        "llm_attempted": 0,
        "llm_failed": 0,
        "llm_cache_hit": 0,
        "llm_raw_items": 0,
        "llm_kept": 0,
        "llm_dropped_ungrounded": 0,
    }
    for section in sections:
        candidates.extend(_structural(domain, section))
        llm_cands, st = await _llm_pass(domain, section, arts)
        candidates.extend(llm_cands)
        for k, v in st.items():
            llm_stats[k] = int(llm_stats.get(k, 0)) + int(v)

    _flag_ambiguity(candidates)
    await _duplicate_suggestions(candidates, similarity_threshold)

    by_sig: dict[str, dict[str, Any]] = {}
    for cand in candidates:
        sig = str(cand["signature"])
        if sig in by_sig:
            by_sig[sig]["evidence"].extend(cand["evidence"])
            alts = set(by_sig[sig].get("alt_labels") or []) | set(cand.get("alt_labels") or [])
            by_sig[sig]["alt_labels"] = sorted(alts)
            if cand.get("definition") and not by_sig[sig].get("definition"):
                by_sig[sig]["definition"] = cand["definition"]
            by_sig[sig]["duplicate_of_suggestions"] = list(
                by_sig[sig].get("duplicate_of_suggestions") or []
            ) + list(cand.get("duplicate_of_suggestions") or [])
        else:
            by_sig[sig] = cand

    repo_id = semantic_repository_id(domain, "vocabulary")
    existing = fold_candidates(
        arts.read_proposals(repo_id), arts.read_decisions(), domain=domain, layer="vocabulary"
    )
    written = 0
    suppressed = 0
    for sig, cand in by_sig.items():
        prior = existing.get(sig)
        if prior is not None and prior.status == "rejected":
            grew = len({e.get("page_id") for e in cand["evidence"]}) >= prior.evidence_page_count + 3
            if not (force or grew):
                suppressed += 1
                continue
        arts.append_proposal(repo_id, cand)
        written += 1

    register_domain(arts, domain)
    return {
        "status": "ok",
        "dry_run": False,
        "layer": "vocabulary",
        "domain": domain,
        "section_count": len(sections),
        "candidates_written": written,
        "candidates_suppressed": suppressed,
        **llm_stats,
    }
