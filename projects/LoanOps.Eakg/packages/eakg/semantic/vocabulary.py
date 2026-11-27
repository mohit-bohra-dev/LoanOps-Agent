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
    distinct_source_count,
    fold_candidates,
    normalize_label,
    quote_hash,
    semantic_repository_id,
    signature,
)
from packages.eakg.semantic.termhood import (
    SCORING_VERSION,
    apply_queue_cap,
    build_corpus_stats,
    nesting_pairs,
    score_candidates,
)

_HEADING = re.compile(r"^#{1,4}\s+(.+?)\s*#*\s*$")
_DEFN = re.compile(r"^\*{0,2}([A-Z][\w /&-]{2,60}?)\*{0,2}\s*[:\u2014-]\s+(.{8,})$")
_ACRONYM = re.compile(
    r"\b([A-Z][A-Za-z0-9 /&-]{2,60}?)\s+\(([A-Z]{2,12})\)\b"
)
_BOLD_TERM = re.compile(r"\*\*([A-Z][\w /&-]{2,60}?)\*\*")
_MAX_LABEL = 120
_PROMPT_VERSION = "candidate-term-extraction-v3"

_LLM_SYSTEM = (
    "You extract controlled-vocabulary terms from one SOP section. "
    'Return STRICT JSON object {"items": [...]} where each item has keys: '
    "pref_label, alt_labels (list), definition, quote. "
    "quote MUST be copied verbatim from the section. "
    "pref_label MUST appear as a contiguous substring of quote. "
    'Return {"items": []} when nothing is extractable.'
)
_VERIFY_SYSTEM = (
    "You verify whether a preferred label is a domain-specific term in the "
    "given SOP quote/section. Return STRICT JSON "
    '{"accept": true|false, "reason": "..."}.'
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


def _sop_evidence(section: dict[str, Any], quote: str) -> dict[str, Any]:
    page_id = str(section["page_id"])
    section_key = str(section["section_key"])
    q = _clip(quote)
    return {
        "source_type": "sop_page",
        "source_id": page_id,
        "source_version": str(section.get("source_version") or ""),
        "locator": {"page_id": page_id, "section_key": section_key},
        "page_id": page_id,
        "section_key": section_key,
        "quote": q,
        "quote_hash": quote_hash(quote),
        "stale": False,
    }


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
    label_generated: bool = False,
    extraction: dict[str, Any] | None = None,
) -> dict[str, Any]:
    label = _clip(label)
    pref = _clip(pref_label or label)
    sig = signature(domain, kind, pref, layer="vocabulary")
    now = utc_now_iso()
    evidence = [_sop_evidence(section, quote)]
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
        "source_forms": [pref],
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
        "label_generated": label_generated,
        "evidence": evidence,
        "duplicate_of_suggestions": [],
        "extraction": extraction,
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
        unwrapped: Any = data.get("items")
        if not isinstance(unwrapped, list):
            unwrapped = data.get("candidates")
        if not isinstance(unwrapped, list):
            for value in data.values():
                if (
                    isinstance(value, list)
                    and len(value) > 0
                    and all(isinstance(x, dict) for x in value)
                ):
                    unwrapped = value
                    break
        data = unwrapped if isinstance(unwrapped, list) else []
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


def _label_in_quote(pref: str, quote: str) -> bool:
    return normalize_label(pref) in normalize_label(quote) or pref.lower() in quote.lower()


async def _few_shot_block(
    section: dict[str, Any],
    demos: list[dict[str, str]],
) -> str:
    if not demos:
        return ""
    lines = ["EXAMPLES:"]
    for d in demos:
        lines.append(
            f"- pref_label={d.get('pref_label')!r} quote={d.get('quote')!r} "
            f"note={d.get('note') or 'approved'}"
        )
    return "\n".join(lines) + "\n\n"


async def _select_demos(
    section: dict[str, Any],
    pool: list[dict[str, str]],
    *,
    k: int,
) -> list[dict[str, str]]:
    if k <= 0 or not pool:
        return []
    try:
        embedder = get_embedding_provider()
        sec_emb = await embedder.embed(str(section.get("text") or "")[:1500])
        sec_vec = list(sec_emb.vector)
    except Exception:  # noqa: BLE001
        return pool[:k]

    def _cos(a: list[float], b: list[float]) -> float:
        if not a or not b or len(a) != len(b):
            return 0.0
        import math

        dot = sum(x * y for x, y in zip(a, b, strict=False))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return dot / (na * nb) if na and nb else 0.0

    scored: list[tuple[float, dict[str, str]]] = []
    for d in pool:
        try:
            emb = await embedder.embed(str(d.get("pref_label") or ""))
            scored.append((_cos(sec_vec, list(emb.vector)), d))
        except Exception:  # noqa: BLE001
            scored.append((0.0, d))
    scored.sort(key=lambda t: -t[0])
    return [d for _, d in scored[:k]]


async def _llm_pass(
    domain: str,
    section: dict[str, Any],
    arts: AbstractEakgArtifactStore,
    *,
    prompt_version: str = _PROMPT_VERSION,
    few_shot_k: int = 4,
    self_verify: bool = True,
    demo_pool: list[dict[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Return (candidates, stats) with llm_attempted / kept / failed / dropped_ungrounded."""
    stats = {
        "llm_attempted": 0,
        "llm_failed": 0,
        "llm_cache_hit": 0,
        "llm_raw_items": 0,
        "llm_kept": 0,
        "llm_dropped_ungrounded": 0,
        "llm_verify_rejected": 0,
        "llm_label_generated": 0,
    }
    model_id = "configured"
    try:
        chat = get_chat_provider()
        model_id = str(
            getattr(chat, "model", None)
            or getattr(chat, "model_id", None)
            or getattr(chat, "_model", None)
            or "configured"
        )
    except Exception:  # noqa: BLE001
        chat = None  # type: ignore[assignment]

    cache_key = f"semantic.vocab_cache.{section['section_hash']}.{prompt_version}.{model_id}"
    cached = arts.get_kv(cache_key)
    if isinstance(cached, dict) and isinstance(cached.get("items"), list):
        items = cached["items"]
        stats["llm_cache_hit"] = 1
    else:
        stats["llm_attempted"] = 1
        demos = await _select_demos(section, demo_pool or [], k=few_shot_k)
        demo_txt = await _few_shot_block(section, demos)
        prompt = (
            f"{demo_txt}SECTION TITLE: {section['title']}\n\n"
            f"SECTION TEXT:\n{section['text'][:4000]}"
        )
        try:
            if chat is None:
                raise RuntimeError("no chat provider")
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
    run_id = f"vocab:{domain}:{section['section_hash'][:12]}"
    extraction_base = {
        "method": "llm",
        "extractor_version": "vocabulary-v2",
        "prompt_version": prompt_version,
        "model": model_id,
        "run_id": run_id,
        "created_at": utc_now_iso(),
    }
    for item in items:
        pref = str(item.get("pref_label") or item.get("label") or "")
        quote = str(item.get("quote") or "")
        if not pref or not quote or quote not in section_text:
            stats["llm_dropped_ungrounded"] += 1
            continue
        label_generated = not _label_in_quote(pref, quote)
        if label_generated:
            stats["llm_label_generated"] += 1
        if self_verify and chat is not None:
            try:
                vprompt = (
                    f"TERM: {pref}\nQUOTE: {quote}\n"
                    f"SECTION TITLE: {section['title']}\n"
                )
                vresp = await chat.complete(
                    vprompt, system=_VERIFY_SYSTEM, json_mode=True, max_tokens=256
                )
                verdict = _parse_llm_json(vresp.content)
                # verify returns object; _parse may wrap — accept dict at item[0] or raw
                if isinstance(verdict, list) and verdict:
                    verdict_obj = verdict[0]
                else:
                    # re-parse as object
                    import json as _json

                    try:
                        text = vresp.content.strip()
                        if text.startswith("```"):
                            text = re.sub(r"^```[a-zA-Z]*\n?|\n?```$", "", text).strip()
                        data = _json.loads(text)
                    except Exception:  # noqa: BLE001
                        data = {"accept": True}
                    verdict_obj = data if isinstance(data, dict) else {"accept": True}
                if not bool(verdict_obj.get("accept", True)):
                    stats["llm_verify_rejected"] += 1
                    continue
            except Exception:  # noqa: BLE001
                pass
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
                label_generated=label_generated,
                extraction=dict(extraction_base),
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


async def _duplicate_suggestions(
    candidates: list[dict[str, Any]],
    threshold: float,
    *,
    top_k: int = 5,
    classify_duplicates: bool = False,
    classify_max_pairs: int = 20,
) -> None:
    """Nearest-neighbour style dedup suggestions (cap comparisons per item).

    Still never auto-merges. For large N, each item only keeps top_k peers above
    threshold instead of storing a full O(n²) suggestion list.
    """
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
        peers: list[tuple[float, int]] = []
        for j in range(n):
            if i == j:
                continue
            score = _cos(vectors[i], vectors[j])
            if score >= threshold:
                peers.append((score, j))
        peers.sort(key=lambda t: -t[0])
        suggestions = list(candidates[i].get("duplicate_of_suggestions") or [])
        for score, j in peers[:top_k]:
            suggestions.append(
                {
                    "candidate_id": candidates[j]["candidate_id"],
                    "label": candidates[j]["label"],
                    "score": round(score, 4),
                    "reason": "embedding_nn",
                    "requires_review": True,
                }
            )
        candidates[i]["duplicate_of_suggestions"] = suggestions

    if classify_duplicates:
        from packages.eakg.semantic.relation_check import classify_duplicate_suggestions

        await classify_duplicate_suggestions(
            candidates, max_pairs=classify_max_pairs
        )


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


def _demo_pool_from_existing(
    existing: dict[str, Any],
) -> list[dict[str, str]]:
    pool: list[dict[str, str]] = []
    for st in existing.values():
        status = getattr(st, "status", "")
        if status not in {"approved", "rejected"}:
            continue
        quote = ""
        for ev in getattr(st, "evidence", []) or []:
            if isinstance(ev, dict) and ev.get("quote"):
                quote = str(ev["quote"])
                break
        pool.append(
            {
                "pref_label": str(getattr(st, "pref_label", None) or getattr(st, "label", "")),
                "quote": quote or str(getattr(st, "label", "")),
                "note": status,
            }
        )
    return pool


def _emit_nesting_hints(
    arts: AbstractEakgArtifactStore,
    domain: str,
    candidates: list[dict[str, Any]],
    *,
    dry_run: bool,
) -> int:
    """Write proposed broader/narrower on taxonomy layer from nested MWEs."""
    from packages.eakg.semantic.confidence import score_confidence as _sc

    pairs = nesting_pairs(candidates)
    written = 0
    taxo_repo = semantic_repository_id(domain, "taxonomy")
    for parent, child in pairs:
        for kind, src, tgt in (("broader", child, parent), ("narrower", parent, child)):
            sig = signature(domain, kind, f"{src}|{tgt}", layer="taxonomy")
            now = utc_now_iso()
            prop = {
                "candidate_id": sig,
                "domain": domain,
                "layer": "taxonomy",
                "kind": kind,
                "label": f"{src} {kind} {tgt}",
                "pref_label": f"{src} {kind} {tgt}",
                "alt_labels": [],
                "hidden_labels": [],
                "definition": "",
                "normalized_label": normalize_label(f"{src} {kind} {tgt}"),
                "signature": sig,
                "status": "proposed",
                "source": "structural",
                "proposed_by": "structural",
                "confidence": _sc(source="structural", evidence=[], ambiguous=False, grounded=True),
                "relation": {"source": src, "target": tgt, "predicate": kind},
                "evidence": [],
                "created_at": now,
                "updated_at": now,
            }
            if not dry_run:
                arts.append_proposal(taxo_repo, prop)
            written += 1
    return written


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
    queue_cap = int(params.get("queue_cap") or 200)
    scoring_version = str(params.get("scoring_version") or SCORING_VERSION)
    prompt_version = str(params.get("prompt_version") or _PROMPT_VERSION)
    few_shot_k = int(params.get("few_shot_k") if params.get("few_shot_k") is not None else 4)
    self_verify = bool(params.get("self_verify") if params.get("self_verify") is not None else True)
    emit_nesting = bool(
        params.get("emit_nesting_hints") if params.get("emit_nesting_hints") is not None else True
    )
    enable_structured = bool(params.get("enable_structured") or False)
    rebuild_structured_index = bool(params.get("rebuild_structured_index") or False)
    classify_duplicates = bool(params.get("classify_duplicates") or False)
    _cap_raw = params.get("classify_max_pairs")
    classify_max_pairs = int(_cap_raw) if _cap_raw is not None else 20
    save_extraction_run = bool(
        params.get("save_extraction_run")
        if params.get("save_extraction_run") is not None
        else True
    )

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
            "queue_cap": queue_cap,
        }

    # Contrastive stats: domain spaces vs all other crawled pages.
    space_by_page: dict[str, str] = {}
    manifest = arts.get_kv("docs.crawl_manifest")
    if isinstance(manifest, dict) and isinstance(manifest.get("pages"), dict):
        for pid, entry in manifest["pages"].items():
            if isinstance(entry, dict):
                space_by_page[str(pid)] = str(entry.get("space_key") or "")
    domain_spaces = set(space_keys) if space_keys else None
    # Load extra sections for "other" weirdness when space filter set.
    all_sections = _load_sections(arts, None) if space_keys else sections
    corpus_stats = build_corpus_stats(
        all_sections,
        domain_space_keys=domain_spaces,
        space_by_page=space_by_page,
    )

    repo_id = semantic_repository_id(domain, "vocabulary")
    existing = fold_candidates(
        arts.read_proposals(repo_id), arts.read_decisions(), domain=domain, layer="vocabulary"
    )
    demo_pool = _demo_pool_from_existing(existing)

    candidates: list[dict[str, Any]] = []
    llm_stats = {
        "llm_attempted": 0,
        "llm_failed": 0,
        "llm_cache_hit": 0,
        "llm_raw_items": 0,
        "llm_kept": 0,
        "llm_dropped_ungrounded": 0,
        "llm_verify_rejected": 0,
        "llm_label_generated": 0,
    }
    for section in sections:
        candidates.extend(_structural(domain, section))
        llm_cands, st = await _llm_pass(
            domain,
            section,
            arts,
            prompt_version=prompt_version,
            few_shot_k=few_shot_k,
            self_verify=self_verify,
            demo_pool=demo_pool,
        )
        candidates.extend(llm_cands)
        for k, v in st.items():
            llm_stats[k] = int(llm_stats.get(k, 0)) + int(v)

    _flag_ambiguity(candidates)
    score_candidates(candidates, corpus_stats=corpus_stats, scoring_version=scoring_version)
    await _duplicate_suggestions(
        candidates,
        similarity_threshold,
        classify_duplicates=classify_duplicates,
        classify_max_pairs=classify_max_pairs,
    )

    extraction_run_report: dict[str, Any] = {}
    if save_extraction_run:
        from packages.eakg.semantic.eval_metrics import Grade
        from packages.eakg.semantic.extraction_runs import write_extraction_run

        structural_cands = [
            c for c in candidates if str(c.get("source") or "") != "llm"
        ]
        llm_cands = [c for c in candidates if str(c.get("source") or "") == "llm"]
        page_ids = sorted(
            {
                str(s.get("page_id") or "")
                for s in sections
                if str(s.get("page_id") or "")
            }
        )
        gold_grades: dict[str, Grade] = {}
        gold_blob = arts.get_kv(f"semantic.vocab_gold.{domain}")
        raw_grades = gold_blob.get("grades") if isinstance(gold_blob, dict) else None
        if isinstance(raw_grades, dict):
            for gk, gv in raw_grades.items():
                if gv == "term" or gv == "near-term" or gv == "not":
                    gold_grades[str(gk)] = gv
        snapshot = {
            k: params[k]
            for k in (
                "domain",
                "max_sections",
                "queue_cap",
                "prompt_version",
                "scoring_version",
                "few_shot_k",
                "self_verify",
                "enable_structured",
            )
            if k in params
        }
        snapshot.setdefault("domain", domain)
        snapshot.setdefault("max_sections", max_sections)
        snapshot.setdefault("queue_cap", queue_cap)
        snapshot.setdefault("prompt_version", prompt_version)
        snapshot.setdefault("scoring_version", scoring_version)
        extraction_run_report = write_extraction_run(
            domain=domain,
            structural=structural_cands,
            llm=llm_cands,
            arts=arts,
            page_ids=page_ids,
            section_count=len(sections),
            prompt_version=prompt_version,
            scoring_version=scoring_version,
            params_snapshot=snapshot,
            gold_grades=gold_grades or None,
        )

    by_sig: dict[str, dict[str, Any]] = {}
    for cand in candidates:
        sig = str(cand["signature"])
        if sig in by_sig:
            by_sig[sig]["evidence"].extend(cand["evidence"])
            alts = set(by_sig[sig].get("alt_labels") or []) | set(cand.get("alt_labels") or [])
            by_sig[sig]["alt_labels"] = sorted(alts)
            forms = set(by_sig[sig].get("source_forms") or []) | set(cand.get("source_forms") or [])
            by_sig[sig]["source_forms"] = sorted(forms)
            if cand.get("definition") and not by_sig[sig].get("definition"):
                by_sig[sig]["definition"] = cand["definition"]
            by_sig[sig]["duplicate_of_suggestions"] = list(
                by_sig[sig].get("duplicate_of_suggestions") or []
            ) + list(cand.get("duplicate_of_suggestions") or [])
            if float(cand.get("composite_score") or 0) > float(
                by_sig[sig].get("composite_score") or 0
            ):
                by_sig[sig]["composite_score"] = cand.get("composite_score")
                by_sig[sig]["signals"] = cand.get("signals")
        else:
            by_sig[sig] = cand

    scored_list = list(by_sig.values())
    capped = apply_queue_cap(scored_list, queue_cap=queue_cap)

    written = 0
    suppressed = 0
    for cand in capped:
        sig = str(cand["signature"])
        prior = existing.get(sig)
        if prior is not None and prior.status == "rejected":
            grew = distinct_source_count(cand["evidence"]) >= prior.evidence_page_count + 3
            if not (force or grew):
                suppressed += 1
                continue
        arts.append_proposal(repo_id, cand)
        written += 1

    nesting_written = 0
    if emit_nesting:
        nesting_written = _emit_nesting_hints(arts, domain, capped, dry_run=False)

    structured_report: dict[str, Any] = {}
    if enable_structured:
        from packages.eakg.semantic.structured_vocab import run_structured_corroboration

        index_report: dict[str, Any] = {}
        if rebuild_structured_index:
            from packages.eakg.semantic.structured_index_build import build_structured_index

            index_report = build_structured_index({**params, "_arts": arts})
        structured_report = await run_structured_corroboration({**params, "_arts": arts})
        if index_report:
            structured_report = {**structured_report, "index_build": index_report}

    register_domain(arts, domain)
    out: dict[str, Any] = {
        "status": "ok",
        "dry_run": False,
        "layer": "vocabulary",
        "domain": domain,
        "section_count": len(sections),
        "candidates_scored": len(scored_list),
        "candidates_written": written,
        "candidates_suppressed": suppressed,
        "queue_cap": queue_cap,
        "scoring_version": scoring_version,
        "nesting_hints_written": nesting_written,
        "structured": structured_report,
        **llm_stats,
    }
    if extraction_run_report:
        out["extraction_run_id"] = extraction_run_report.get("run_id")
        out["extraction_run_path"] = extraction_run_report.get("rel_path")
        out["extraction_run"] = {
            "summary": extraction_run_report.get("summary"),
            "path": extraction_run_report.get("path"),
        }
    return out
