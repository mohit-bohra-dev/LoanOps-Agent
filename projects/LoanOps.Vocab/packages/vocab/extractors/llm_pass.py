"""Wave 4 Optional Extractor: Quote-grounded LLM vocabulary extraction pass."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import re
import threading
from collections.abc import Coroutine
from typing import TypeVar

from packages.common.providers.factory import get_chat_provider
from packages.vocab.config_schema import LlmPassConfig
from packages.vocab.models import (
    DocumentSegment,
    ExtractorDependencyHealth,
    ExtractorId,
    ExtractorMetadata,
    RawMention,
)

_T = TypeVar("_T")

_DEFAULT_SYSTEM_PROMPT = (
    "You are an enterprise domain vocabulary extractor. "
    "Given a document segment, extract domain-specific concepts, terms, acronyms, "
    "and regulatory/operational phrases.\n"
    "Return JSON only: {\"items\": [{\"label\": \"...\", \"kind\": \"concept|acronym|code|process\", "
    "\"definition\": \"...\", \"alt_labels\": [\"...\"], \"quote\": \"exact substring from text\"}]}.\n"
    "Rules:\n"
    "1. Every item MUST include a verbatim 'quote' copied exactly from the provided text.\n"
    "2. Prefer concise canonical noun phrases for 'label'.\n"
    "3. Omit generic English words and boilerplate."
)


def _run_coro(coro: Coroutine[object, object, _T]) -> _T:
    """Run an async coroutine from synchronous extractor context safely."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _parse_llm_items(content: str) -> list[dict[str, object]]:
    """Parse JSON list of candidate dicts from LLM output, tolerating fences/wrappers."""
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?|\n?```$", "", text).strip()
    try:
        data: object = json.loads(text)
    except Exception:  # noqa: BLE001
        return []

    if isinstance(data, dict):
        unwrapped: object = data.get("items")
        if not isinstance(unwrapped, list):
            unwrapped = data.get("candidates")
        if not isinstance(unwrapped, list):
            for val in data.values():
                if (
                    isinstance(val, list)
                    and len(val) > 0
                    and all(isinstance(x, dict) for x in val)
                ):
                    unwrapped = val
                    break
        data = unwrapped

    if not isinstance(data, list):
        return []
    return [x for x in data if isinstance(x, dict)]


def _locate_quote(segment_text: str, quote: str, label: str) -> tuple[int, int, str, bool]:
    """Find verbatim span in segment_text. Returns (start, end, verbatim_quote, grounded)."""
    if quote:
        idx = segment_text.find(quote)
        if idx >= 0:
            return idx, idx + len(quote), quote, True
        low_idx = segment_text.lower().find(quote.lower())
        if low_idx >= 0:
            verbatim = segment_text[low_idx : low_idx + len(quote)]
            return low_idx, low_idx + len(verbatim), verbatim, True
    if label:
        idx = segment_text.lower().find(label.lower())
        if idx >= 0:
            verbatim = segment_text[idx : idx + len(label)]
            return idx, idx + len(verbatim), verbatim, False
    return 0, 0, quote or label, False


class LlmPassExtractor:
    """Optional quote-grounded LLM pass via configured ChatProvider."""

    extractor_id: ExtractorId = "llm_pass"
    version = "llm-pass-v1"

    def health_check(self) -> ExtractorDependencyHealth:
        try:
            chat = get_chat_provider()
            provider_name = type(chat).__name__
            return ExtractorDependencyHealth(
                extractor_id=self.extractor_id,
                available=True,
                version=self.version,
                details=f"Chat provider ready ({provider_name})",
            )
        except Exception as exc:  # noqa: BLE001
            return ExtractorDependencyHealth(
                extractor_id=self.extractor_id,
                available=False,
                version=self.version,
                details=f"Chat provider unavailable: {exc}",
                install_hint="Configure LLM__PROVIDER in .env / environment settings",
            )

    def metadata(self) -> ExtractorMetadata:
        return ExtractorMetadata(
            extractor_id=self.extractor_id,
            display_name="LLM Pass (Optional)",
            wave=4,
            badge="experimental",
            technique="Quote-grounded LLM term & definition extraction via ChatProvider",
            description=(
                "Optional LLM pass that extracts domain terms, acronyms, definitions, "
                "and synonyms with verbatim quote grounding."
            ),
            strengths=[
                "Captures implicit domain concepts and prose definitions missed by rules",
                "Extracts concise definitions and alternative labels per term",
                "Quote-grounding check drops hallucinated terms not present in source text",
            ],
            tradeoffs=[
                "Higher latency and token cost than deterministic extractors",
                "Non-deterministic output across runs; capped by max_segments",
            ],
            dependencies=["loanops-common:get_chat_provider"],
            health=self.health_check(),
            config_schema=LlmPassConfig.model_json_schema(),
            default_config=LlmPassConfig().model_dump(),
        )

    def extract(
        self,
        segments: list[DocumentSegment],
        config: dict[str, object],
        *,
        cancel_event: threading.Event | None = None,
    ) -> list[RawMention]:
        cfg = LlmPassConfig.model_validate(config)
        chat = get_chat_provider()
        system_prompt = cfg.system_prompt_override.strip() or _DEFAULT_SYSTEM_PROMPT
        mentions: list[RawMention] = []

        for seg in segments[: cfg.max_segments]:
            if cancel_event and cancel_event.is_set():
                break
            snippet = seg.text[: cfg.max_chars_per_segment]
            if not snippet.strip():
                continue

            prompt = (
                f"DOCUMENT TITLE: {seg.title or seg.doc_id}\n"
                f"SECTION: {seg.section_key}\n\n"
                f"TEXT:\n{snippet}"
            )
            resp = _run_coro(
                chat.complete(
                    prompt,
                    system=system_prompt,
                    temperature=cfg.temperature,
                    max_tokens=cfg.max_tokens,
                    json_mode=True,
                )
            )
            items = _parse_llm_items(resp.content)
            for item in items:
                label = str(item.get("label") or "").strip()
                if not label:
                    continue
                raw_quote = str(item.get("quote") or "").strip()
                start_char, end_char, verbatim_quote, grounded = _locate_quote(
                    seg.text, raw_quote, label
                )
                if cfg.require_quote_grounding and not grounded:
                    continue

                kind = str(item.get("kind") or "concept").strip() or "concept"
                definition = (
                    str(item.get("definition") or "").strip()
                    if cfg.extract_definitions
                    else ""
                )
                raw_alts = item.get("alt_labels")
                alt_labels = (
                    [str(a).strip() for a in raw_alts if str(a).strip()]
                    if isinstance(raw_alts, list)
                    else []
                )
                mentions.append(
                    RawMention(
                        surface_form=label,
                        kind=kind,
                        definition=definition,
                        alt_labels=alt_labels,
                        doc_id=seg.doc_id,
                        segment_id=seg.segment_id,
                        source_type=seg.source_type,
                        locator=dict(seg.locator),
                        start_char=start_char,
                        end_char=end_char,
                        quote=verbatim_quote,
                        extractor_id=self.extractor_id,
                        extractor_version=self.version,
                        raw_score=0.85 if grounded else 0.65,
                        features={
                            "llm_model": resp.model,
                            "grounded": grounded,
                        },
                    )
                )

        return mentions
