"""Wave 3 Extractor: NetworkX TextRank Co-occurrence Graph Centrality."""

from __future__ import annotations

import re
import threading

import networkx as nx  # type: ignore[import-untyped]
from packages.vocab.config_schema import TextRankConfig
from packages.vocab.extractors.rake_ext import _DEFAULT_STOPWORDS
from packages.vocab.models import (
    DocumentSegment,
    ExtractorDependencyHealth,
    ExtractorId,
    ExtractorMetadata,
    RawMention,
)

_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9'-]{1,30}")


class TextRankExtractor:
    """Graph-based TextRank extractor using NetworkX PageRank + phrase reconstruction."""

    extractor_id: ExtractorId = "textrank_ext"
    version = "textrank-nx-v1"

    def health_check(self) -> ExtractorDependencyHealth:
        return ExtractorDependencyHealth(
            extractor_id=self.extractor_id,
            available=True,
            version=f"networkx-{nx.__version__}",
            details="NetworkX PageRank co-occurrence graph ready",
        )

    def metadata(self) -> ExtractorMetadata:
        return ExtractorMetadata(
            extractor_id=self.extractor_id,
            display_name="TextRank (Co-occurrence Graph)",
            wave=3,
            badge="experimental",
            technique="Word co-occurrence graph + deterministic PageRank + contiguous phrase reconstruction",
            description="Captures globally central concepts in long manuals and policy handbooks via graph centrality.",
            strengths=[
                "Identifies thematic concepts across long documents",
                "Deterministic PageRank (tol=1e-6) via NetworkX",
            ],
            tradeoffs=[
                "Slower on very large corpora due to graph construction",
                "May miss rare but critical regulatory codes",
            ],
            dependencies=["networkx>=3.2"],
            health=self.health_check(),
            config_schema=TextRankConfig.model_json_schema(),
            default_config=TextRankConfig().model_dump(),
        )

    def extract(
        self,
        segments: list[DocumentSegment],
        config: dict[str, object],
        *,
        cancel_event: threading.Event | None = None,
    ) -> list[RawMention]:
        cfg = TextRankConfig.model_validate(config)
        graph: nx.Graph = nx.Graph()
        seg_tokens: list[tuple[DocumentSegment, list[tuple[str, str, int, int]]]] = []

        for seg in segments:
            if cancel_event and cancel_event.is_set():
                break
            toks: list[tuple[str, str, int, int]] = []
            for m in _TOKEN.finditer(seg.text):
                raw = m.group(0)
                low = raw.lower()
                if low in _DEFAULT_STOPWORDS or len(low) < 2:
                    toks.append((raw, "", m.start(), m.end()))
                else:
                    toks.append((raw, low, m.start(), m.end()))
                    graph.add_node(low)
            seg_tokens.append((seg, toks))

            content_only = [t[1] for t in toks if t[1]]
            for i, w1 in enumerate(content_only):
                for j in range(i + 1, min(i + cfg.window_size, len(content_only))):
                    w2 = content_only[j]
                    if w1 == w2:
                        continue
                    if graph.has_edge(w1, w2):
                        graph[w1][w2]["weight"] += 1.0
                    else:
                        graph.add_edge(w1, w2, weight=1.0)

        if graph.number_of_nodes() == 0:
            return []

        ranks = nx.pagerank(
            graph,
            alpha=cfg.damping,
            max_iter=cfg.max_iter,
            tol=cfg.tol,
            weight="weight",
        )
        top_words = {
            w
            for w, _score in sorted(ranks.items(), key=lambda x: (-x[1], x[0]))[: cfg.top_k_words]
        }

        phrases: dict[str, tuple[float, DocumentSegment, int, int, str]] = {}
        for seg, toks in seg_tokens:
            if cancel_event and cancel_event.is_set():
                break
            run: list[tuple[str, str, int, int]] = []

            def _flush() -> None:
                if not run:
                    return
                if len(run) > cfg.max_phrase_words:
                    items = run[: cfg.max_phrase_words]
                else:
                    items = run
                norm = " ".join(x[1] for x in items)
                score = sum(float(ranks.get(x[1], 0.0)) for x in items)
                if norm not in phrases or score > phrases[norm][0]:
                    s_off = items[0][2]
                    e_off = items[-1][3]
                    phrases[norm] = (score, seg, s_off, e_off, seg.text[s_off:e_off])

            for item in toks:
                if item[1] in top_words:
                    run.append(item)
                else:
                    _flush()
                    run = []
            _flush()

        ordered = sorted(phrases.items(), key=lambda kv: (-kv[1][0], kv[0]))[: cfg.top_n]
        mentions: list[RawMention] = []
        for _norm, (score, seg, s_off, e_off, surf) in ordered:
            mentions.append(
                RawMention(
                    surface_form=surf,
                    kind="concept",
                    doc_id=seg.doc_id,
                    segment_id=seg.segment_id,
                    source_type=seg.source_type,
                    locator=seg.locator,
                    start_char=seg.start_char + s_off,
                    end_char=seg.start_char + e_off,
                    quote=surf,
                    extractor_id=self.extractor_id,
                    extractor_version=self.version,
                    raw_score=round(score, 6),
                    features={"textrank_score": round(score, 6)},
                )
            )
        return mentions
