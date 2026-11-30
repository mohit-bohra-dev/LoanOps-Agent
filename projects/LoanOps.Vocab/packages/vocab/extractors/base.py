"""ExtractorPlugin protocol and registry for deterministic vocabulary extractors."""

from __future__ import annotations

import threading
from typing import Protocol

from packages.vocab.models import (
    DocumentSegment,
    ExtractorDependencyHealth,
    ExtractorId,
    ExtractorMetadata,
    RawMention,
)


class ExtractorPlugin(Protocol):
    """Contract every deterministic vocabulary extractor must satisfy."""

    extractor_id: ExtractorId
    version: str

    def metadata(self) -> ExtractorMetadata: ...

    def health_check(self) -> ExtractorDependencyHealth: ...

    def extract(
        self,
        segments: list[DocumentSegment],
        config: dict[str, object],
        *,
        cancel_event: threading.Event | None = None,
    ) -> list[RawMention]: ...


class ExtractorRegistry:
    """In-process registry of available deterministic extractors."""

    def __init__(self) -> None:
        self._plugins: dict[str, ExtractorPlugin] = {}

    def register(self, plugin: ExtractorPlugin) -> None:
        self._plugins[plugin.extractor_id] = plugin

    def get(self, extractor_id: str) -> ExtractorPlugin | None:
        return self._plugins.get(extractor_id)

    def list_metadata(self) -> list[ExtractorMetadata]:
        return [p.metadata() for p in self._plugins.values()]

    def metadata_map(self) -> dict[str, ExtractorMetadata]:
        return {p.extractor_id: p.metadata() for p in self._plugins.values()}


def default_registry() -> ExtractorRegistry:
    """Build registry with all 6 deterministic extractors + optional LLM pass."""
    from packages.vocab.extractors.cvalue import CValueExtractor
    from packages.vocab.extractors.llm_pass import LlmPassExtractor
    from packages.vocab.extractors.rake_ext import RakeExtractor
    from packages.vocab.extractors.regex_rules import RegexRulesExtractor
    from packages.vocab.extractors.spacy_np import SpacyNpExtractor
    from packages.vocab.extractors.textrank_ext import TextRankExtractor
    from packages.vocab.extractors.yake_ext import YakeExtractor

    reg = ExtractorRegistry()
    reg.register(RegexRulesExtractor())
    reg.register(SpacyNpExtractor())
    reg.register(CValueExtractor())
    reg.register(YakeExtractor())
    reg.register(RakeExtractor())
    reg.register(TextRankExtractor())
    reg.register(LlmPassExtractor())
    return reg
