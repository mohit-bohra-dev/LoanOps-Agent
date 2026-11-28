"""Wave 1 Extractor: spaCy Linguistic POS Patterns & Noun Chunks."""

from __future__ import annotations

import threading

from packages.vocab.config_schema import SpacyNpConfig
from packages.vocab.models import (
    DocumentSegment,
    ExtractorDependencyHealth,
    ExtractorId,
    ExtractorMetadata,
    RawMention,
)


class SpacyNpExtractor:
    """Deterministic linguistic noun-chunk & POS-sequence extractor via spaCy."""

    extractor_id: ExtractorId = "spacy_np"
    version = "spacy-np-v1"

    def health_check(self) -> ExtractorDependencyHealth:
        try:
            import spacy

            has_model = spacy.util.is_package("en_core_web_sm")
            spacy_ver = str(getattr(spacy, "__version__", "unknown"))
            if has_model:
                return ExtractorDependencyHealth(
                    extractor_id=self.extractor_id,
                    available=True,
                    version=f"spacy-{spacy_ver}",
                    details="spacy + en_core_web_sm ready",
                )
            return ExtractorDependencyHealth(
                extractor_id=self.extractor_id,
                available=False,
                version=f"spacy-{spacy_ver}",
                details="Model en_core_web_sm is not installed",
                install_hint="uv run python -m spacy download en_core_web_sm",
            )
        except Exception as exc:  # noqa: BLE001
            return ExtractorDependencyHealth(
                extractor_id=self.extractor_id,
                available=False,
                version="unavailable",
                details=str(exc),
                install_hint="uv add spacy && python -m spacy download en_core_web_sm",
            )

    def metadata(self) -> ExtractorMetadata:
        return ExtractorMetadata(
            extractor_id=self.extractor_id,
            display_name="spaCy Linguistic (POS & Noun Chunks)",
            wave=1,
            badge="recommended",
            technique="Grammatical noun_chunks + Matcher POS sequences (ADJ* NOUN+, NOUN ADP NOUN)",
            description="Syntactic phrase extractor using spaCy POS tagging, dependency noun chunks, and deterministic lemmas.",
            strengths=[
                "High recall on prose noun phrases and compound technical terms",
                "Provides grammatical head nouns and deterministic lemmas",
                "Batched O(N) execution via nlp.pipe",
            ],
            tradeoffs=[
                "Requires en_core_web_sm (~50 MB RAM)",
                "Captures generic noun phrases unless paired with C-value scoring",
            ],
            dependencies=["spacy<4", "en_core_web_sm"],
            health=self.health_check(),
            config_schema=SpacyNpConfig.model_json_schema(),
            default_config=SpacyNpConfig().model_dump(),
        )

    def extract(
        self,
        segments: list[DocumentSegment],
        config: dict[str, object],
        *,
        cancel_event: threading.Event | None = None,
    ) -> list[RawMention]:
        cfg = SpacyNpConfig.model_validate(config)
        import spacy
        from spacy.matcher import Matcher

        if not spacy.util.is_package(cfg.model_name):
            raise RuntimeError(
                f"spaCy model {cfg.model_name!r} not installed; run: python -m spacy download {cfg.model_name}"
            )
        nlp = spacy.load(cfg.model_name, disable=["ner"])
        matcher = Matcher(nlp.vocab)
        if cfg.extract_pos_patterns:
            matcher.add(
                "ADJ_NOUN",
                [[{"POS": "ADJ", "OP": "*"}, {"POS": {"IN": ["NOUN", "PROPN"]}, "OP": "+"}]],
            )
            matcher.add(
                "NOUN_ADP_NOUN",
                [[{"POS": {"IN": ["NOUN", "PROPN"]}}, {"POS": "ADP"}, {"POS": {"IN": ["NOUN", "PROPN"]}, "OP": "+"}]],
            )

        texts = [seg.text for seg in segments]
        mentions: list[RawMention] = []
        for seg, doc in zip(segments, nlp.pipe(texts, batch_size=cfg.batch_size), strict=False):
            if cancel_event and cancel_event.is_set():
                break
            seen_spans: set[tuple[int, int]] = set()
            if cfg.extract_noun_chunks:
                for chunk in doc.noun_chunks:
                    toks = [t for t in chunk if not t.is_stop and not t.is_punct]
                    if not (cfg.min_tokens <= len(toks) <= cfg.max_tokens):
                        continue
                    span_key = (chunk.start_char, chunk.end_char)
                    if span_key in seen_spans:
                        continue
                    seen_spans.add(span_key)
                    surface = chunk.text.strip()
                    lemma = " ".join(t.lemma_.lower() for t in toks) if cfg.use_lemma else surface.lower()
                    mentions.append(
                        RawMention(
                            surface_form=surface,
                            kind="concept",
                            doc_id=seg.doc_id,
                            segment_id=seg.segment_id,
                            source_type=seg.source_type,
                            locator=seg.locator,
                            start_char=seg.start_char + chunk.start_char,
                            end_char=seg.start_char + chunk.end_char,
                            quote=surface,
                            extractor_id=self.extractor_id,
                            extractor_version=self.version,
                            raw_score=0.75,
                            features={"source": "noun_chunk", "lemma": lemma},
                        )
                    )
            if cfg.extract_pos_patterns:
                for _mid, start, end in matcher(doc):
                    span = doc[start:end]
                    if not (cfg.min_tokens <= len(span) <= cfg.max_tokens):
                        continue
                    span_key = (span.start_char, span.end_char)
                    if span_key in seen_spans:
                        continue
                    seen_spans.add(span_key)
                    surface = span.text.strip()
                    mentions.append(
                        RawMention(
                            surface_form=surface,
                            kind="concept",
                            doc_id=seg.doc_id,
                            segment_id=seg.segment_id,
                            source_type=seg.source_type,
                            locator=seg.locator,
                            start_char=seg.start_char + span.start_char,
                            end_char=seg.start_char + span.end_char,
                            quote=surface,
                            extractor_id=self.extractor_id,
                            extractor_version=self.version,
                            raw_score=0.7,
                            features={"source": "pos_pattern"},
                        )
                    )
        return mentions
