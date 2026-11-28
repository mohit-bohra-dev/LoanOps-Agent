"""Wave 1 Extractor: Pure-Python C-value / NC-value Nested Multi-Word Terms."""

from __future__ import annotations

import math
import re
import threading
from collections import Counter, defaultdict

from packages.vocab.config_schema import CValueConfig
from packages.vocab.models import (
    DocumentSegment,
    ExtractorDependencyHealth,
    ExtractorId,
    ExtractorMetadata,
    RawMention,
)

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9'-]{1,30}")
_STOPWORDS = frozenset(
    {
        "the", "a", "an", "and", "or", "of", "to", "in", "for", "on", "with",
        "by", "is", "are", "was", "were", "be", "been", "being", "that", "this",
        "these", "those", "it", "its", "as", "at", "from", "if", "when", "where",
        "which", "who", "will", "shall", "may", "can", "must", "not", "no",
    }
)


class CValueExtractor:
    """Corpus-level nested multi-word termhood extractor using C-value + NC-value."""

    extractor_id: ExtractorId = "cvalue"
    version = "cvalue-nc-v1"

    def health_check(self) -> ExtractorDependencyHealth:
        return ExtractorDependencyHealth(
            extractor_id=self.extractor_id,
            available=True,
            version=self.version,
            details="Pure Python in-tree C-value/NC-value ready",
        )

    def metadata(self) -> ExtractorMetadata:
        return ExtractorMetadata(
            extractor_id=self.extractor_id,
            display_name="C-value / NC-value (Nested MWE)",
            wave=1,
            badge="recommended",
            technique="Nested multi-word termhood discounting + context-word NC-value",
            description="Identifies domain-specific multi-word terms across a corpus by discounting sub-phrases nested inside longer terms.",
            strengths=[
                "Best multi-word term precision across multi-document corpora",
                "Pure Python; <15 MB RAM; zero external models",
                "Naturally ranks nested domain phrases above generic fragments",
            ],
            tradeoffs=[
                "Requires min_freq >= 2 across documents for optimal precision",
                "Lower recall on single-occurrence terms in ad-hoc docs",
            ],
            dependencies=["stdlib"],
            health=self.health_check(),
            config_schema=CValueConfig.model_json_schema(),
            default_config=CValueConfig().model_dump(),
        )

    def extract(
        self,
        segments: list[DocumentSegment],
        config: dict[str, object],
        *,
        cancel_event: threading.Event | None = None,
    ) -> list[RawMention]:
        cfg = CValueConfig.model_validate(config)
        freq: Counter[str] = Counter()
        ctx_freq: Counter[str] = Counter()
        first_hit: dict[str, tuple[DocumentSegment, int, int, str]] = {}

        for seg in segments:
            if cancel_event and cancel_event.is_set():
                break
            matches = list(_WORD.finditer(seg.text))
            words = [m.group(0) for m in matches]
            lowers = [w.lower() for w in words]
            n = len(words)
            for size in range(cfg.min_ngram, cfg.max_ngram + 1):
                for i in range(0, n - size + 1):
                    sub = lowers[i : i + size]
                    if sub[0] in _STOPWORDS or sub[-1] in _STOPWORDS:
                        continue
                    if sum(1 for t in sub if t not in _STOPWORDS) == 0:
                        continue
                    gram = " ".join(sub)
                    freq[gram] += 1
                    if i > 0 and lowers[i - 1] not in _STOPWORDS:
                        ctx_freq[lowers[i - 1]] += 1
                    if i + size < n and lowers[i + size] not in _STOPWORDS:
                        ctx_freq[lowers[i + size]] += 1
                    if gram not in first_hit:
                        start = matches[i].start()
                        end = matches[i + size - 1].end()
                        surface = seg.text[start:end]
                        first_hit[gram] = (seg, start, end, surface)

        candidates = [g for g, cnt in freq.items() if cnt >= cfg.min_freq]
        by_len: dict[int, list[str]] = defaultdict(list)
        for g in candidates:
            by_len[len(g.split())].append(g)

        total_ctx = max(sum(ctx_freq.values()), 1)
        scored: list[tuple[float, str]] = []
        for gram in candidates:
            toks = gram.split()
            glen = len(toks)
            nested_freqs: list[int] = []
            for longer_len in range(glen + 1, cfg.max_ngram + 1):
                for longer in by_len.get(longer_len, []):
                    lt = longer.split()
                    for j in range(len(lt) - glen + 1):
                        if lt[j : j + glen] == toks:
                            nested_freqs.append(freq[longer])
                            break
            f = float(freq[gram])
            if glen == 1:
                c_val = math.log2(2) * f
            elif nested_freqs:
                c_val = math.log2(glen) * max(f - sum(nested_freqs) / len(nested_freqs), 0.0)
            else:
                c_val = math.log2(glen) * f
            ctx_score = sum(ctx_freq.get(t, 0) for t in toks) / total_ctx * 100.0
            nc_val = (1.0 - cfg.nc_weight) * c_val + cfg.nc_weight * ctx_score
            if nc_val > 0.0:
                scored.append((nc_val, gram))

        scored.sort(key=lambda x: (-x[0], x[1]))
        mentions: list[RawMention] = []
        for nc_val, gram in scored[: cfg.top_n]:
            seg, start, end, surface = first_hit[gram]
            mentions.append(
                RawMention(
                    surface_form=surface,
                    kind="concept",
                    doc_id=seg.doc_id,
                    segment_id=seg.segment_id,
                    source_type=seg.source_type,
                    locator=seg.locator,
                    start_char=seg.start_char + start,
                    end_char=seg.start_char + end,
                    quote=surface,
                    extractor_id=self.extractor_id,
                    extractor_version=self.version,
                    raw_score=round(nc_val, 4),
                    features={"freq": freq[gram], "nc_value": round(nc_val, 4)},
                )
            )
        return mentions
