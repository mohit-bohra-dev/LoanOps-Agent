"""Wave 2 Extractor: Pure-Python RAKE (Rapid Automatic Keyword Extraction)."""

from __future__ import annotations

import re
import threading
from collections import Counter

from packages.vocab.config_schema import RakeConfig
from packages.vocab.models import (
    DocumentSegment,
    ExtractorDependencyHealth,
    ExtractorId,
    ExtractorMetadata,
    RawMention,
)

_DEFAULT_STOPWORDS = frozenset(
    {
        "a", "about", "above", "after", "again", "against", "all", "am", "an", "and",
        "any", "are", "as", "at", "be", "because", "been", "before", "being", "below",
        "between", "both", "but", "by", "can", "did", "do", "does", "doing", "down",
        "during", "each", "few", "for", "from", "further", "had", "has", "have",
        "having", "he", "her", "here", "hers", "herself", "him", "himself", "his",
        "how", "i", "if", "in", "into", "is", "it", "its", "itself", "just", "me",
        "more", "most", "must", "my", "myself", "no", "nor", "not", "now", "of", "off",
        "on", "once", "only", "or", "other", "our", "ours", "ourselves", "out", "over",
        "own", "same", "shall", "she", "should", "so", "some", "such", "than", "that",
        "the", "their", "theirs", "them", "themselves", "then", "there", "these", "they",
        "this", "those", "through", "to", "too", "under", "until", "up", "very", "was",
        "we", "were", "what", "when", "where", "which", "while", "who", "whom", "why",
        "will", "with", "you", "your", "yours", "yourself", "yourselves",
    }
)
_SENT_SPLIT = re.compile(r"[.!?,;:\n\r()\[\]{}\"']+")
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'-]*")


class RakeExtractor:
    """Pure-Python RAKE phrase extractor (deg(w)/freq(w), zero NLTK dependency)."""

    extractor_id: ExtractorId = "rake_ext"
    version = "rake-py-v1"

    def health_check(self) -> ExtractorDependencyHealth:
        return ExtractorDependencyHealth(
            extractor_id=self.extractor_id,
            available=True,
            version=self.version,
            details="Pure Python RAKE ready (zero NLTK download)",
        )

    def metadata(self) -> ExtractorMetadata:
        return ExtractorMetadata(
            extractor_id=self.extractor_id,
            display_name="RAKE (Rapid Phrase Extraction)",
            wave=2,
            badge="baseline",
            technique="Stopword/delimiter phrase splitting with word degree/frequency ratio",
            description="Fast single-pass phrase extractor ideal for bulleted checklists, SOP tables, and short procedural sections.",
            strengths=[
                "Pure Python; <1 MB RAM; O(N) single pass",
                "Zero external model or NLTK corpus downloads",
                "Great on bulleted lists and structured checklists",
            ],
            tradeoffs=[
                "Sensitive to stopword list coverage",
                "Can emit long fragments on unpunctuated prose",
            ],
            dependencies=["stdlib"],
            health=self.health_check(),
            config_schema=RakeConfig.model_json_schema(),
            default_config=RakeConfig().model_dump(),
        )

    def extract(
        self,
        segments: list[DocumentSegment],
        config: dict[str, object],
        *,
        cancel_event: threading.Event | None = None,
    ) -> list[RawMention]:
        cfg = RakeConfig.model_validate(config)
        stops = _DEFAULT_STOPWORDS | {s.lower() for s in cfg.custom_stopwords}
        mentions: list[RawMention] = []

        for seg in segments:
            if cancel_event and cancel_event.is_set():
                break
            phrases: list[tuple[str, int, int, list[str]]] = []
            cursor = 0
            for chunk in _SENT_SPLIT.split(seg.text):
                chunk_start = seg.text.find(chunk, cursor)
                if chunk_start < 0:
                    chunk_start = cursor
                cursor = chunk_start + len(chunk)
                current: list[tuple[str, int, int]] = []
                for wm in _WORD.finditer(chunk):
                    tok = wm.group(0)
                    if tok.lower() in stops or len(tok) < cfg.min_char_length:
                        if current:
                            p_start = chunk_start + current[0][1]
                            p_end = chunk_start + current[-1][2]
                            words = [x[0].lower() for x in current]
                            if cfg.min_words <= len(words) <= cfg.max_words:
                                phrases.append((seg.text[p_start:p_end], p_start, p_end, words))
                            current = []
                    else:
                        current.append((tok, wm.start(), wm.end()))
                if current:
                    p_start = chunk_start + current[0][1]
                    p_end = chunk_start + current[-1][2]
                    words = [x[0].lower() for x in current]
                    if cfg.min_words <= len(words) <= cfg.max_words:
                        phrases.append((seg.text[p_start:p_end], p_start, p_end, words))

            word_freq: Counter[str] = Counter()
            word_deg: Counter[str] = Counter()
            for _surf, _s, _e, words in phrases:
                deg = len(words) - 1
                for w in words:
                    word_freq[w] += 1
                    word_deg[w] += deg

            word_score = {
                w: (word_deg[w] + word_freq[w]) / float(word_freq[w])
                for w in word_freq
            }
            scored_phrases: list[tuple[float, str, int, int]] = []
            seen_norm: set[str] = set()
            for surf, s_off, e_off, words in phrases:
                norm = " ".join(words)
                if norm in seen_norm:
                    continue
                seen_norm.add(norm)
                sc = sum(word_score[w] for w in words)
                if sc >= cfg.min_score:
                    scored_phrases.append((sc, surf, s_off, e_off))

            scored_phrases.sort(key=lambda x: (-x[0], x[1]))
            for sc, surf, s_off, e_off in scored_phrases[: cfg.top_n]:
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
                        raw_score=round(sc, 4),
                        features={"rake_score": round(sc, 4)},
                    )
                )
        return mentions
