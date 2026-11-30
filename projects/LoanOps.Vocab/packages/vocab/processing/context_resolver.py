"""Context resolver for vocabulary mentions (ADR-038).

Assigns organizational, application, and process context from curated
``data/ontology/context_map.yaml`` with an opt-in, unverified LLM fallback.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import re
from collections.abc import Coroutine
from pathlib import Path
from typing import TypeVar

import yaml  # type: ignore[import-untyped]

from packages.common.providers.factory import get_chat_provider
from packages.vocab.models import ContextSource, DefinitionContext, DocumentSegment, RawMention

_T = TypeVar("_T")

_DEFAULT_MAP_PATH = Path("data/ontology/context_map.yaml")

_LLM_CONTEXT_SYSTEM_PROMPT = (
    "You are an enterprise taxonomy assistant. Given a document excerpt and term, "
    "infer the organizational context as JSON only:\n"
    '{"department": "...", "application": "...", "process": "...", "note": "..."}\n'
    "Use empty string for any unknown field. Do not invent facts outside the excerpt."
)


def _run_coro(coro: Coroutine[object, object, _T]) -> _T:
    """Run an async coroutine from synchronous pipeline context safely."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def load_context_map(map_path: Path | None = None) -> dict[str, dict[str, dict[str, str]]]:
    """Load curated context map YAML; returns empty buckets if file is absent."""
    path = map_path if map_path is not None else _DEFAULT_MAP_PATH
    if not path.is_file():
        return {"space_keys": {}, "repositories": {}, "applications": {}, "doc_prefixes": {}}
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {"space_keys": {}, "repositories": {}, "applications": {}, "doc_prefixes": {}}
    out: dict[str, dict[str, dict[str, str]]] = {}
    for bucket in ("space_keys", "repositories", "applications", "doc_prefixes"):
        section = raw.get(bucket)
        parsed_bucket: dict[str, dict[str, str]] = {}
        if isinstance(section, dict):
            for k, v in section.items():
                if isinstance(k, str) and isinstance(v, dict):
                    parsed_bucket[k] = {
                        str(fk): str(fv) for fk, fv in v.items() if fv is not None
                    }
        out[bucket] = parsed_bucket
    return out


def _entry_to_context(entry: dict[str, str], *, default_domain: str) -> DefinitionContext:
    return DefinitionContext(
        department=entry.get("department", ""),
        domain=entry.get("domain", "") or default_domain,
        application=entry.get("application", ""),
        process=entry.get("process", ""),
        note=entry.get("note", ""),
    )


def _match_curated(
    mention: RawMention,
    segment: DocumentSegment | None,
    cmap: dict[str, dict[str, dict[str, str]]],
    *,
    default_domain: str,
) -> DefinitionContext | None:
    space_key = segment.space_key.strip() if segment else ""
    if not space_key:
        space_key = str(mention.locator.get("space_key") or "").strip()
    if space_key and space_key in cmap["space_keys"]:
        return _entry_to_context(cmap["space_keys"][space_key], default_domain=default_domain)

    repo = str(mention.locator.get("repository") or mention.locator.get("repo") or "").strip()
    if not repo and segment:
        repo = str(segment.locator.get("repository") or segment.locator.get("repo") or "").strip()
    if repo and repo in cmap["repositories"]:
        return _entry_to_context(cmap["repositories"][repo], default_domain=default_domain)

    app = str(mention.locator.get("application") or mention.locator.get("app") or "").strip()
    if not app and segment:
        app = str(segment.locator.get("application") or segment.locator.get("app") or "").strip()
    if app and app in cmap["applications"]:
        return _entry_to_context(cmap["applications"][app], default_domain=default_domain)

    doc_low = mention.doc_id.strip().lower()
    for prefix, entry in cmap["doc_prefixes"].items():
        if doc_low.startswith(prefix.lower()):
            return _entry_to_context(entry, default_domain=default_domain)
    return None


def _infer_context_llm(
    mention: RawMention,
    segment: DocumentSegment | None,
    *,
    default_domain: str,
) -> DefinitionContext | None:
    """Opt-in LLM fallback via get_chat_provider(); result is always unverified."""
    excerpt = (segment.text[:1200] if segment else mention.quote[:1200]).strip()
    if not excerpt:
        return None
    chat = get_chat_provider()
    user_prompt = (
        f"Term: {mention.surface_form}\n"
        f"Doc ID: {mention.doc_id}\n"
        f"Excerpt:\n{excerpt}"
    )
    resp = _run_coro(
        chat.complete(
            user_prompt,
            system=_LLM_CONTEXT_SYSTEM_PROMPT,
            temperature=0.1,
            max_tokens=256,
            json_mode=True,
        )
    )
    text = resp.content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?|\n?```$", "", text).strip()
    try:
        parsed: object = json.loads(text)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(parsed, dict):
        return None
    dept = str(parsed.get("department") or "").strip()
    app = str(parsed.get("application") or "").strip()
    proc = str(parsed.get("process") or "").strip()
    note = str(parsed.get("note") or "").strip()
    if not (dept or app or proc or note):
        return None
    return DefinitionContext(
        department=dept,
        domain=default_domain,
        application=app,
        process=proc,
        note=note,
    )


def resolve_mention_contexts(
    mentions: list[RawMention],
    segments: list[DocumentSegment],
    *,
    domain: str,
    enable_llm_fallback: bool = False,
    map_path: Path | None = None,
) -> dict[str, int]:
    """Attach DefinitionContext to mentions in-place; returns stage counts."""
    cmap = load_context_map(map_path)
    seg_by_key: dict[tuple[str, str], DocumentSegment] = {
        (s.doc_id, s.segment_id): s for s in segments
    }
    seg_by_doc: dict[str, DocumentSegment] = {}
    for s in segments:
        seg_by_doc.setdefault(s.doc_id, s)

    mapped = 0
    llm_inferred = 0
    unmapped = 0

    for m in mentions:
        if m.context is not None:
            if m.context_source == "llm_inferred":
                llm_inferred += 1
            else:
                mapped += 1
            continue

        seg = seg_by_key.get((m.doc_id, m.segment_id)) or seg_by_doc.get(m.doc_id)
        ctx = _match_curated(m, seg, cmap, default_domain=domain)
        if ctx is not None:
            m.context = ctx
            m.context_source = "curated_map"
            mapped += 1
            continue

        if enable_llm_fallback:
            try:
                inferred = _infer_context_llm(m, seg, default_domain=domain)
            except Exception:  # noqa: BLE001
                inferred = None
            if inferred is not None:
                m.context = inferred
                m.context_source = "llm_inferred"
                llm_inferred += 1
                continue

        m.context = DefinitionContext(domain=domain)
        src: ContextSource = "curated_map"
        m.context_source = src
        unmapped += 1

    return {
        "input": len(mentions),
        "output": len(mentions),
        "mapped": mapped,
        "llm_inferred": llm_inferred,
        "unmapped": unmapped,
    }
