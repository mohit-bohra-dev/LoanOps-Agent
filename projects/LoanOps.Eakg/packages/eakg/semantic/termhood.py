"""Termhood scoring for vocabulary candidates (vocabulary-multi-source P1)."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from packages.eakg.semantic.state import normalize_label

_TOKEN = re.compile(r"[a-z0-9]+")
SCORING_VERSION = "termhood-v1"


@dataclass
class CorpusStats:
    """N-gram frequencies for one domain vs the rest of the crawl."""

    domain_ngrams: Counter[str] = field(default_factory=Counter)
    other_ngrams: Counter[str] = field(default_factory=Counter)
    domain_doc_freq: Counter[str] = field(default_factory=Counter)
    domain_tokens: int = 0
    other_tokens: int = 0
    docs_in_domain: int = 0

    def add_document(self, text: str, *, in_domain: bool) -> None:
        tokens = _TOKEN.findall(normalize_label(text))
        if not tokens:
            return
        seen: set[str] = set()
        n = len(tokens)
        if in_domain:
            self.domain_tokens += n
            self.docs_in_domain += 1
        else:
            self.other_tokens += n
        for size in (1, 2, 3, 4):
            for i in range(0, n - size + 1):
                gram = " ".join(tokens[i : i + size])
                if in_domain:
                    self.domain_ngrams[gram] += 1
                    seen.add(gram)
                else:
                    self.other_ngrams[gram] += 1
        if in_domain:
            for gram in seen:
                self.domain_doc_freq[gram] += 1


def build_corpus_stats(
    sections: list[dict[str, Any]],
    *,
    domain_space_keys: set[str] | None,
    space_by_page: dict[str, str] | None = None,
) -> CorpusStats:
    """Build stats from section dicts (`text`, optional `page_id`).

    When ``domain_space_keys`` is None, all sections count as in-domain
    (weirdness falls back to 1.0).
    """
    stats = CorpusStats()
    space_by_page = space_by_page or {}
    for sec in sections:
        page_id = str(sec.get("page_id") or "")
        space = space_by_page.get(page_id, "")
        if domain_space_keys is None:
            in_domain = True
        else:
            in_domain = space in domain_space_keys if space else True
        stats.add_document(str(sec.get("text") or ""), in_domain=in_domain)
    return stats


def _c_value(norm: str, freq: int, nested_freqs: list[int]) -> float:
    tokens = norm.split()
    n = max(len(tokens), 1)
    if n == 1:
        return math.log2(2) * float(freq)
    if nested_freqs:
        avg = sum(nested_freqs) / len(nested_freqs)
        return math.log2(n) * max(float(freq) - avg, 0.0)
    return math.log2(n) * float(freq)


def _weirdness(norm: str, stats: CorpusStats, *, eps: float = 1e-9) -> float:
    f_d = float(stats.domain_ngrams.get(norm, 0))
    f_o = float(stats.other_ngrams.get(norm, 0))
    if stats.other_tokens <= 0:
        return 1.0
    rel_d = f_d / max(stats.domain_tokens, 1)
    rel_o = f_o / max(stats.other_tokens, 1)
    return rel_d / (rel_o + eps)


def score_candidates(
    candidates: list[dict[str, Any]],
    *,
    corpus_stats: CorpusStats,
    scoring_version: str = SCORING_VERSION,
) -> list[dict[str, Any]]:
    """Attach ``signals`` + ``composite_score``; return same list (mutated)."""
    norms = [str(c.get("normalized_label") or normalize_label(str(c.get("label") or ""))) for c in candidates]
    # Parent multi-word norms that contain child as contiguous subsequence.
    by_len: dict[int, list[str]] = defaultdict(list)
    for n in set(norms):
        by_len[len(n.split())].append(n)

    for cand, norm in zip(candidates, norms, strict=False):
        if not norm:
            cand["signals"] = {"scoring_version": scoring_version}
            cand["composite_score"] = 0.0
            continue
        freq = int(corpus_stats.domain_ngrams.get(norm, 0)) or max(
            len(cand.get("evidence") or []), 1
        )
        nested: list[int] = []
        toks = norm.split()
        nlen = len(toks)
        for longer in by_len.get(nlen + 1, []) + by_len.get(nlen + 2, []):
            lt = longer.split()
            for i in range(len(lt) - nlen + 1):
                if lt[i : i + nlen] == toks:
                    nested.append(int(corpus_stats.domain_ngrams.get(longer, 0)))
                    break
        c_val = _c_value(norm, freq, nested)
        df = int(corpus_stats.domain_doc_freq.get(norm, 0)) or 1
        weird = _weirdness(norm, corpus_stats)
        fam = {
            str((e or {}).get("source_type") or "sop_page")
            for e in (cand.get("evidence") or [])
            if isinstance(e, dict)
        }
        source_family_count = max(len(fam), 1)
        label_gen = bool(cand.get("label_generated"))
        # Weighted composite — weights versioned with scoring_version.
        composite = (
            0.35 * math.log1p(c_val)
            + 0.25 * math.log1p(df)
            + 0.20 * math.log1p(weird)
            + 0.15 * math.log1p(float(source_family_count))
            + 0.05 * math.log1p(float(freq))
        )
        if label_gen:
            composite *= 0.5
        if str(cand.get("source") or "") == "llm" and not label_gen:
            composite += 0.05
        cand["signals"] = {
            "scoring_version": scoring_version,
            "c_value": round(c_val, 4),
            "doc_freq": df,
            "weirdness": round(weird, 4),
            "occurrence_count": freq,
            "source_family_count": source_family_count,
            "label_generated": label_gen,
        }
        cand["composite_score"] = round(composite, 6)
    return candidates


def apply_queue_cap(
    scored: list[dict[str, Any]], *, queue_cap: int
) -> list[dict[str, Any]]:
    """Keep top ``queue_cap`` by composite_score (stable by signature)."""
    if queue_cap <= 0 or len(scored) <= queue_cap:
        return scored
    ordered = sorted(
        scored,
        key=lambda c: (
            -float(c.get("composite_score") or 0.0),
            str(c.get("signature") or c.get("candidate_id") or ""),
        ),
    )
    return ordered[:queue_cap]


def nesting_pairs(candidates: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Return (parent_norm, child_norm) where child tokens ⊂ parent contiguous."""
    norms = sorted(
        {
            str(c.get("normalized_label") or normalize_label(str(c.get("label") or "")))
            for c in candidates
            if c.get("normalized_label") or c.get("label")
        },
        key=lambda n: (-len(n.split()), n),
    )
    pairs: list[tuple[str, str]] = []
    for i, parent in enumerate(norms):
        pt = parent.split()
        if len(pt) < 2:
            continue
        for child in norms[i + 1 :]:
            ct = child.split()
            if len(ct) >= len(pt) or not ct:
                continue
            for j in range(len(pt) - len(ct) + 1):
                if pt[j : j + len(ct)] == ct:
                    pairs.append((parent, child))
                    break
    return pairs
