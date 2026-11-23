"""SOP → ontology candidate discovery (ADR-035 Phase 2, manual pipeline).

Discovery is **non-mutating** with respect to any approved ontology: it only
appends ``pending_review`` candidates to the ``ontology:<domain>`` proposals
stream. It never edits a release or the active pointer.

Pipeline:
    1. Load SOP pages/sections from the crawl manifest + SOP page cache.
    2. Deterministic structural pass (headings / If-When rules / thresholds).
    3. Optional grounded LLM pass (cached by section hash, quote-grounded).
    4. Embedding clustering + synonym match against the active release.
    5. Signature dedupe + rejected-suppression, then append proposals.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from packages.common.providers.factory import get_chat_provider, get_embedding_provider
from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.ontology_review import register_domain
from packages.eakg.ontology_state import (
    CandidateState,
    fold_candidates,
    normalize_label,
    ontology_repository_id,
    quote_hash,
    signature,
)

# --- structural extractors (minimal duplicates of process_extract patterns) --
_HEADING = re.compile(r"^#{1,4}\s+(.+?)\s*#*\s*$")
_DEFN = re.compile(r"^\*{0,2}([A-Z][\w /&-]{2,60}?)\*{0,2}\s*[:\u2014-]\s+(.{8,})$")
_IF_WHEN = re.compile(r"^\s*(?:[-*]\s*)?(If|When)\s+(.+?),\s*(.+)$", re.IGNORECASE)
_MUST = re.compile(r"\b(must|shall|required to|may not|cannot)\b", re.IGNORECASE)
_ORDERED = re.compile(r"^\s*(\d+)\.\s+(.+)$")
_RELATION = re.compile(
    r"^(.{3,60}?)\s+"
    r"(is part of|belongs to|depends on|requires|is a type of|relates to)"
    r"\s+(.{3,60})$",
    re.IGNORECASE,
)
_SYNONYM = re.compile(
    r"(.{2,60}?)\s*(?:\(|,)?\s*(?:also known as|a\.?k\.?a\.?|also called)\s+(.{2,60})",
    re.IGNORECASE,
)
_THRESHOLD = re.compile(
    r"(\d+)\s+(calendar days?|business days?|days?|months?)", re.IGNORECASE
)
_MAX_LABEL = 120
_ROUGH_USD_PER_1K = 0.0005


def _clip(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    return cleaned if len(cleaned) <= _MAX_LABEL else cleaned[: _MAX_LABEL - 1].rstrip() + "\u2026"


def _section_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _split_sections(page_id: str, body: str) -> list[dict[str, Any]]:
    """Split a page body into heading-delimited sections."""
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


def _make_candidate(
    domain: str, kind: str, label: str, section: dict[str, Any], quote: str, source: str
) -> dict[str, Any]:
    label = _clip(label)
    sig = signature(domain, kind, label)
    now = utc_now_iso()
    return {
        "candidate_id": sig,
        "domain": domain,
        "kind": kind,
        "label": label,
        "normalized_label": normalize_label(label),
        "signature": sig,
        "status": "pending_review",
        "source": source,
        "evidence": [
            {
                "page_id": section["page_id"],
                "section_key": section["section_key"],
                "quote": _clip(quote),
                "quote_hash": quote_hash(quote),
            }
        ],
        "created_at": now,
        "updated_at": now,
    }


def _structural_candidates(domain: str, section: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    title = str(section["title"])
    text = str(section["text"])

    if title and title != "_preamble" and len(title) >= 3:
        out.append(_make_candidate(domain, "concept", title, section, title, "structural"))

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        dm = _DEFN.match(line)
        if dm:
            out.append(
                _make_candidate(domain, "concept", dm.group(1), section, line, "structural")
            )
        iw = _IF_WHEN.match(line)
        if iw:
            rule_label = f"{iw.group(1)} {iw.group(2)} then {iw.group(3)}"
            out.append(_make_candidate(domain, "rule", rule_label, section, line, "structural"))
        elif _MUST.search(line):
            out.append(_make_candidate(domain, "rule", line, section, line, "structural"))
        om = _ORDERED.match(raw)
        if om:
            out.append(
                _make_candidate(domain, "process_step", om.group(2), section, line, "structural")
            )
        rel = _RELATION.match(line)
        if rel:
            rel_label = f"{rel.group(1).strip()} {rel.group(2)} {rel.group(3).strip()}"
            out.append(
                _make_candidate(domain, "relationship", rel_label, section, line, "structural")
            )
        syn = _SYNONYM.search(line)
        if syn:
            out.append(
                _make_candidate(domain, "synonym_add", syn.group(2), section, line, "structural")
            )
    return out


# ------------------------------- LLM pass ---------------------------------
_LLM_SYSTEM = (
    "You extract ontology candidates from a single SOP section. "
    "Return STRICT JSON: a list of objects with keys 'kind' "
    "(one of concept|rule|relationship|process_step|synonym_add), 'label', and "
    "'quote'. The quote MUST be copied verbatim from the section text. "
    "Return [] when nothing is extractable."
)


async def _llm_candidates(
    domain: str, section: dict[str, Any], arts: AbstractEakgArtifactStore
) -> list[dict[str, Any]]:
    cache_key = f"ontology.extract_cache.{section['section_hash']}"
    cached = arts.get_kv(cache_key)
    if isinstance(cached, dict) and isinstance(cached.get("items"), list):
        items = cached["items"]
    else:
        chat = get_chat_provider()
        prompt = f"SECTION TITLE: {section['title']}\n\nSECTION TEXT:\n{section['text'][:4000]}"
        try:
            resp = await chat.complete(prompt, system=_LLM_SYSTEM, json_mode=True, max_tokens=1024)
            items = _parse_llm_json(resp.content)
        except Exception:  # noqa: BLE001 — LLM failures degrade to structural-only
            items = []
        arts.put_kv(cache_key, {"items": items, "cached_at": utc_now_iso()})

    out: list[dict[str, Any]] = []
    section_text = str(section["text"])
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "")
        label = str(item.get("label") or "")
        quote = str(item.get("quote") or "")
        # Ground: drop any item whose quote is not present in the section text.
        if kind not in {"concept", "rule", "relationship", "process_step", "synonym_add"}:
            continue
        if not label or not quote or quote not in section_text:
            continue
        out.append(_make_candidate(domain, kind, label, section, quote, "llm"))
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


# ----------------------------- clustering ---------------------------------
def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


async def _cluster_and_synonym(
    domain: str,
    candidates: list[dict[str, Any]],
    threshold: float,
    active_concepts: list[str],
    arts: AbstractEakgArtifactStore,
) -> list[dict[str, Any]]:
    """Embed labels, merge near-duplicates, and convert matches against active
    release concepts into ``synonym_add`` candidates."""
    if not candidates:
        return candidates
    try:
        embedder = get_embedding_provider()
        labels = [str(c["label"]) for c in candidates] + list(active_concepts)
        vectors: list[list[float]] = []
        for text in labels:
            result = await embedder.embed(text)
            vectors.append(list(result.vector))
    except Exception:  # noqa: BLE001 — no embeddings: each label stands alone
        return candidates

    n = len(candidates)
    active_vecs = vectors[n:]
    merged_into: dict[int, int] = {}
    for i in range(n):
        if i in merged_into:
            continue
        for j in range(i + 1, n):
            if j in merged_into:
                continue
            if candidates[i]["kind"] != candidates[j]["kind"]:
                continue
            if _cosine(vectors[i], vectors[j]) >= threshold:
                merged_into[j] = i

    # Fold merged evidence into the representative candidate.
    for j, i in merged_into.items():
        candidates[i]["evidence"].extend(candidates[j]["evidence"])
    survivors = [c for idx, c in enumerate(candidates) if idx not in merged_into]

    # Reclassify survivors that match an active-release concept as synonyms.
    for idx, cand in enumerate(candidates):
        if idx in merged_into or cand["kind"] != "concept":
            continue
        for ai, aconcept in enumerate(active_concepts):
            if _cosine(vectors[idx], active_vecs[ai]) >= threshold:
                cand["kind"] = "synonym_add"
                cand["label"] = f"{cand['label']} (syn: {aconcept})"
                cand["normalized_label"] = normalize_label(cand["label"])
                cand["signature"] = signature(domain, "synonym_add", cand["label"])
                cand["candidate_id"] = cand["signature"]
                break
    return survivors


def _active_concept_labels(arts: AbstractEakgArtifactStore, domain: str) -> list[str]:
    pointer = arts.get_kv(f"ontology.active.{domain}")
    if not isinstance(pointer, dict) or not pointer.get("version"):
        return []
    release = arts.get_kv(f"ontology.release.{domain}.{pointer['version']}")
    if not isinstance(release, dict):
        return []
    labels: list[str] = []
    for c in release.get("candidates") or []:
        if isinstance(c, dict) and c.get("kind") == "concept" and c.get("label"):
            labels.append(str(c["label"]))
    return labels


# ------------------------------- loader -----------------------------------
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


# -------------------------------- entrypoint ------------------------------
async def run_sop_to_ontology_discovery(params: dict[str, Any]) -> dict[str, Any]:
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
    sample_ratio = float(params.get("sample_ratio") or 1.0)
    similarity_threshold = float(params.get("similarity_threshold") or 0.82)
    dry_run = bool(params.get("dry_run") or False)
    force = bool(params.get("force") or False)

    arts: AbstractEakgArtifactStore = params.get("_arts") or get_eakg_artifact_store()
    arts.ensure_schema()

    all_sections = _load_sections(arts, space_keys)
    if not all_sections:
        return {
            "status": "failed",
            "error": "no_sop_sections: run crawl_confluence_spaces first",
            "candidates_written": 0,
            "dry_run": dry_run,
        }

    # Sample + cap the sections considered.
    if 0.0 < sample_ratio < 1.0:
        keep = max(1, math.ceil(len(all_sections) * sample_ratio))
        all_sections = all_sections[:keep]
    sections = all_sections[:max_sections]
    section_count = len(sections)

    if dry_run:
        est_tokens = sum(len(str(s["text"])) for s in sections) // 4
        return {
            "status": "ok",
            "dry_run": True,
            "section_count": section_count,
            "estimated_tokens": est_tokens,
            "estimated_cost_usd": round(est_tokens / 1000 * _ROUGH_USD_PER_1K, 6),
            "candidates_written": 0,
        }

    # 2. Structural pass.
    candidates: list[dict[str, Any]] = []
    for section in sections:
        candidates.extend(_structural_candidates(domain, section))

    # 3. Optional LLM pass (budget: only when the section set fits max_sections).
    if section_count <= max_sections:
        for section in sections:
            candidates.extend(await _llm_candidates(domain, section, arts))

    # 4. Clustering + synonym match against the active release.
    active_concepts = _active_concept_labels(arts, domain)
    candidates = await _cluster_and_synonym(
        domain, candidates, similarity_threshold, active_concepts, arts
    )

    # Collapse duplicate signatures emitted within this run.
    by_sig: dict[str, dict[str, Any]] = {}
    for cand in candidates:
        sig = str(cand["signature"])
        if sig in by_sig:
            by_sig[sig]["evidence"].extend(cand["evidence"])
        else:
            by_sig[sig] = cand

    # 5. Signature dedupe vs existing proposals + rejected suppression.
    repo_id = ontology_repository_id(domain)
    existing_proposals = arts.read_proposals(repo_id)
    existing_decisions = arts.read_decisions()
    existing_states: dict[str, CandidateState] = fold_candidates(
        existing_proposals, existing_decisions, domain=domain
    )

    written = 0
    suppressed = 0
    now = utc_now_iso()
    for sig, cand in by_sig.items():
        prior = existing_states.get(sig)
        if prior is not None and prior.status == "rejected":
            grew = cand_evidence_pages(cand) >= prior.evidence_page_count + 3
            if not (force or grew):
                suppressed += 1
                continue
        if prior is not None:
            # Append only the newly-discovered evidence as a refreshing snapshot.
            cand = {
                **cand,
                "label": prior.label,
                "kind": prior.kind,
                "status": prior.status,
                "created_at": prior.created_at or now,
                "updated_at": now,
            }
        arts.append_proposal(repo_id, cand)
        written += 1

    register_domain(arts, domain)

    return {
        "status": "ok",
        "dry_run": False,
        "domain": domain,
        "section_count": section_count,
        "candidates_written": written,
        "candidates_suppressed": suppressed,
        "active_version": (arts.get_kv(f"ontology.active.{domain}") or {}).get("version"),
    }


def cand_evidence_pages(cand: dict[str, Any]) -> int:
    pages = {str(e.get("page_id") or "") for e in cand.get("evidence") or [] if e.get("page_id")}
    return len(pages)
