"""Wave 1 Extractor: Deterministic Regex / Structural + Schwartz-Hearst Acronyms."""

from __future__ import annotations

import re
import threading

from packages.vocab.config_schema import RegexRulesConfig
from packages.vocab.models import (
    DocumentSegment,
    ExtractorDependencyHealth,
    ExtractorId,
    ExtractorMetadata,
    RawMention,
)

_DEFN = re.compile(r"^\*{0,2}([A-Z][\w /&-]{2,60}?)\*{0,2}\s*[:\u2014-]\s+(.{8,})$")
_ACRONYM = re.compile(r"\b([A-Z][A-Za-z0-9 /&-]{2,60}?)\s+\(([A-Z][A-Z0-9-]{1,11})\)\b")
_BOLD_TERM = re.compile(r"\*\*([A-Z][\w /&-]{2,60}?)\*\*")
_CODE_TERM = re.compile(
    r"\b((?:Form|Section|Rule|Reg(?:ulation)?|Code|CFR|USC)\s+[A-Z0-9.-]{1,16}|[A-Z]{2,6}-\d{2,5})\b"
)
_CAMEL_OR_SNAKE = re.compile(
    r"\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+|[a-z][a-z0-9]+(?:_[a-z0-9]+)+)\b"
)


def _schwartz_hearst_match(long_form: str, short_form: str) -> bool:
    """Verify short_form letters appear in order as initials/chars in long_form."""
    sf = re.sub(r"[^A-Za-z0-9]", "", short_form).lower()
    lf = re.sub(r"\s+", " ", long_form).strip().lower()
    if not sf or not lf:
        return False
    words = [w for w in re.split(r"[\s/-]+", lf) if w]
    if len(words) >= len(sf):
        initials = "".join(w[0] for w in words if w[0].isalnum())
        if sf in initials:
            return True
    # Subsequence check
    idx = 0
    for ch in lf:
        if idx < len(sf) and ch == sf[idx]:
            idx += 1
    return idx == len(sf)


class RegexRulesExtractor:
    """High-precision deterministic pattern & Schwartz-Hearst acronym extractor."""

    extractor_id: ExtractorId = "regex_rules"
    version = "regex-rules-v2"

    def health_check(self) -> ExtractorDependencyHealth:
        return ExtractorDependencyHealth(
            extractor_id=self.extractor_id,
            available=True,
            version=self.version,
            details="Python stdlib re ready",
        )

    def metadata(self) -> ExtractorMetadata:
        return ExtractorMetadata(
            extractor_id=self.extractor_id,
            display_name="Regex & Structural Rules",
            wave=1,
            badge="recommended",
            technique="Structural headings, inline definitions, Schwartz-Hearst acronyms, codes & identifiers",
            description="Deterministic rule-based scan capturing headings, definitions, acronyms, regulatory codes, and schema identifiers.",
            strengths=[
                "~0.90+ precision on headings, definitions, and acronyms",
                "Zero external dependencies; <1 MB RAM; O(N*P) scan",
                "Captures exact regulatory codes (Form 1098) and camelCase/snake_case symbols",
            ],
            tradeoffs=[
                "Zero recall on unformatted prose noun phrases",
                "Requires pattern maintenance for novel document conventions",
            ],
            dependencies=["stdlib:re"],
            health=self.health_check(),
            config_schema=RegexRulesConfig.model_json_schema(),
            default_config=RegexRulesConfig().model_dump(),
        )

    def extract(
        self,
        segments: list[DocumentSegment],
        config: dict[str, object],
        *,
        cancel_event: threading.Event | None = None,
    ) -> list[RawMention]:
        cfg = RegexRulesConfig.model_validate(config)
        groups = set(cfg.enabled_pattern_groups)
        flags = 0 if cfg.case_sensitive else re.IGNORECASE
        custom_compiled = [re.compile(p, flags) for p in cfg.custom_patterns]
        mentions: list[RawMention] = []

        def _valid_len(s: str) -> bool:
            return cfg.min_term_length <= len(s.strip()) <= cfg.max_term_length

        for seg in segments:
            if cancel_event and cancel_event.is_set():
                break
            text = seg.text
            if "headings" in groups and seg.title and seg.title != "_preamble":
                if _valid_len(seg.title):
                    mentions.append(
                        RawMention(
                            surface_form=seg.title.strip(),
                            kind="concept",
                            doc_id=seg.doc_id,
                            segment_id=seg.segment_id,
                            source_type=seg.source_type,
                            locator=seg.locator,
                            start_char=seg.start_char,
                            end_char=seg.start_char + len(seg.title),
                            quote=seg.title.strip(),
                            extractor_id=self.extractor_id,
                            extractor_version=self.version,
                            raw_score=1.0,
                            features={"pattern": "heading"},
                        )
                    )

            offset = 0
            for raw_line in text.splitlines(keepends=True):
                line = raw_line.strip()
                if line:
                    if "definitions" in groups:
                        dm = _DEFN.match(line)
                        if dm and _valid_len(dm.group(1)):
                            term = dm.group(1).strip()
                            mentions.append(
                                RawMention(
                                    surface_form=term,
                                    kind="concept",
                                    definition=dm.group(2).strip(),
                                    doc_id=seg.doc_id,
                                    segment_id=seg.segment_id,
                                    source_type=seg.source_type,
                                    locator=seg.locator,
                                    start_char=seg.start_char + offset,
                                    end_char=seg.start_char + offset + len(line),
                                    quote=line,
                                    extractor_id=self.extractor_id,
                                    extractor_version=self.version,
                                    raw_score=1.0,
                                    features={"pattern": "definition"},
                                )
                            )
                    if "acronyms" in groups:
                        for am in _ACRONYM.finditer(line):
                            long_f, short_f = am.group(1).strip(), am.group(2).strip()
                            if _valid_len(long_f) and _schwartz_hearst_match(long_f, short_f):
                                mentions.append(
                                    RawMention(
                                        surface_form=long_f,
                                        kind="acronym",
                                        alt_labels=[short_f],
                                        doc_id=seg.doc_id,
                                        segment_id=seg.segment_id,
                                        source_type=seg.source_type,
                                        locator=seg.locator,
                                        start_char=seg.start_char + offset + am.start(),
                                        end_char=seg.start_char + offset + am.end(),
                                        quote=am.group(0),
                                        extractor_id=self.extractor_id,
                                        extractor_version=self.version,
                                        raw_score=0.95,
                                        features={"pattern": "schwartz_hearst", "acronym": short_f},
                                    )
                                )
                    if "bold_terms" in groups:
                        for bm in _BOLD_TERM.finditer(line):
                            term = bm.group(1).strip()
                            if _valid_len(term):
                                mentions.append(
                                    RawMention(
                                        surface_form=term,
                                        kind="concept",
                                        doc_id=seg.doc_id,
                                        segment_id=seg.segment_id,
                                        source_type=seg.source_type,
                                        locator=seg.locator,
                                        start_char=seg.start_char + offset + bm.start(),
                                        end_char=seg.start_char + offset + bm.end(),
                                        quote=bm.group(0),
                                        extractor_id=self.extractor_id,
                                        extractor_version=self.version,
                                        raw_score=0.85,
                                        features={"pattern": "bold_term"},
                                    )
                                )
                    if "codes" in groups:
                        for cm in _CODE_TERM.finditer(line):
                            term = cm.group(1).strip()
                            if _valid_len(term):
                                mentions.append(
                                    RawMention(
                                        surface_form=term,
                                        kind="code",
                                        doc_id=seg.doc_id,
                                        segment_id=seg.segment_id,
                                        source_type=seg.source_type,
                                        locator=seg.locator,
                                        start_char=seg.start_char + offset + cm.start(),
                                        end_char=seg.start_char + offset + cm.end(),
                                        quote=cm.group(0),
                                        extractor_id=self.extractor_id,
                                        extractor_version=self.version,
                                        raw_score=0.9,
                                        features={"pattern": "regulatory_code"},
                                    )
                                )
                    if "identifiers" in groups:
                        for im in _CAMEL_OR_SNAKE.finditer(line):
                            term = im.group(1).strip()
                            if _valid_len(term):
                                mentions.append(
                                    RawMention(
                                        surface_form=term,
                                        kind="identifier",
                                        doc_id=seg.doc_id,
                                        segment_id=seg.segment_id,
                                        source_type=seg.source_type,
                                        locator=seg.locator,
                                        start_char=seg.start_char + offset + im.start(),
                                        end_char=seg.start_char + offset + im.end(),
                                        quote=im.group(0),
                                        extractor_id=self.extractor_id,
                                        extractor_version=self.version,
                                        raw_score=0.8,
                                        features={"pattern": "identifier"},
                                    )
                                )
                    for idx, cpat in enumerate(custom_compiled):
                        for cm in cpat.finditer(line):
                            term = cm.group(0).strip()
                            if _valid_len(term):
                                mentions.append(
                                    RawMention(
                                        surface_form=term,
                                        kind="concept",
                                        doc_id=seg.doc_id,
                                        segment_id=seg.segment_id,
                                        source_type=seg.source_type,
                                        locator=seg.locator,
                                        start_char=seg.start_char + offset + cm.start(),
                                        end_char=seg.start_char + offset + cm.end(),
                                        quote=cm.group(0),
                                        extractor_id=self.extractor_id,
                                        extractor_version=self.version,
                                        raw_score=0.85,
                                        features={"pattern": f"custom_{idx}"},
                                    )
                                )
                offset += len(raw_line)
        return mentions
