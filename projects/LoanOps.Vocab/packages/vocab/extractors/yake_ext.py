"""Wave 2 Extractor: YAKE Unsupervised Single-Document Statistical Keywords."""

from __future__ import annotations

import re
import threading

from packages.vocab.config_schema import YakeConfig
from packages.vocab.models import (
    DocumentSegment,
    ExtractorDependencyHealth,
    ExtractorId,
    ExtractorMetadata,
    RawMention,
)


class YakeExtractor:
    """Unsupervised statistical keyword extractor using YAKE."""

    extractor_id: ExtractorId = "yake_ext"
    version = "yake-v1"

    def health_check(self) -> ExtractorDependencyHealth:
        try:
            import yake  # type: ignore[import-untyped]

            ver = str(getattr(yake, "__version__", "installed"))
            return ExtractorDependencyHealth(
                extractor_id=self.extractor_id,
                available=True,
                version=f"yake-{ver}",
                details="yake statistical keyword extractor ready",
            )
        except Exception as exc:  # noqa: BLE001
            return ExtractorDependencyHealth(
                extractor_id=self.extractor_id,
                available=False,
                version="unavailable",
                details=str(exc),
                install_hint="uv add yake",
            )

    def metadata(self) -> ExtractorMetadata:
        return ExtractorMetadata(
            extractor_id=self.extractor_id,
            display_name="YAKE (Single-Doc Statistical)",
            wave=2,
            badge="baseline",
            technique="Casing, position, frequency, and dispersion statistical keyword extraction",
            description="Single-document statistical extractor requiring no corpus statistics or external models.",
            strengths=[
                "Ideal for single ad-hoc PDF/DOCX uploads without corpus stats",
                "O(N) per document; ~5 MB RAM; language-agnostic",
            ],
            tradeoffs=[
                "Lower precision on boilerplate headings without corpus weirdness",
                "Scores are inverted (lower YAKE score = more salient)",
            ],
            dependencies=["yake>=0.4.8"],
            health=self.health_check(),
            config_schema=YakeConfig.model_json_schema(),
            default_config=YakeConfig().model_dump(),
        )

    def extract(
        self,
        segments: list[DocumentSegment],
        config: dict[str, object],
        *,
        cancel_event: threading.Event | None = None,
    ) -> list[RawMention]:
        import yake

        cfg = YakeConfig.model_validate(config)
        kw_extractor = yake.KeywordExtractor(
            lan=cfg.language,
            n=cfg.max_ngram_size,
            dedupLim=cfg.dedup_threshold,
            dedupFunc=cfg.dedup_func,
            windowsSize=cfg.window_size,
            top=cfg.top_n,
        )
        mentions: list[RawMention] = []
        for seg in segments:
            if cancel_event and cancel_event.is_set():
                break
            if not seg.text.strip():
                continue
            keywords = kw_extractor.extract_keywords(seg.text)
            for kw, score in keywords:
                phrase = str(kw).strip()
                if not phrase:
                    continue
                m = re.search(re.escape(phrase), seg.text, re.IGNORECASE)
                start = m.start() if m else 0
                end = m.end() if m else len(phrase)
                quote = seg.text[start:end] if m else phrase
                # YAKE lower score = better; convert to positive salience in (0, 1]
                salience = round(1.0 / (1.0 + max(float(score), 0.0)), 4)
                mentions.append(
                    RawMention(
                        surface_form=quote,
                        kind="concept",
                        doc_id=seg.doc_id,
                        segment_id=seg.segment_id,
                        source_type=seg.source_type,
                        locator=seg.locator,
                        start_char=seg.start_char + start,
                        end_char=seg.start_char + end,
                        quote=quote,
                        extractor_id=self.extractor_id,
                        extractor_version=self.version,
                        raw_score=salience,
                        features={"yake_raw_score": round(float(score), 6)},
                    )
                )
        return mentions
