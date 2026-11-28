"""Deterministic identifier-aware normalizer and lightweight lemmatizer."""

from __future__ import annotations

import re

from packages.eakg.semantic.state import normalize_label

_CAMEL_SPLIT = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_STOPWORDS = frozenset({"the", "a", "an", "of", "and", "or", "in", "on", "for", "to"})


def split_identifier(text: str) -> str:
    """Split camelCase/PascalCase/snake_case/kebab-case into space-separated words."""
    s = text.replace("_", " ").replace("-", " ")
    s = _CAMEL_SPLIT.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def simple_lemma(token: str) -> str:
    """Deterministic suffix-based English noun/verb singularization."""
    t = token.lower()
    if len(t) <= 3:
        return t
    if t.endswith("ies") and len(t) > 4:
        return t[:-3] + "y"
    if t.endswith(("ses", "xes", "zes", "ches", "shes")) and len(t) > 4:
        return t[:-2]
    if t.endswith("s") and not t.endswith(("ss", "us", "is")):
        return t[:-1]
    return t


def normalize_term(
    surface: str,
    *,
    split_identifiers: bool = True,
    lowercase: bool = True,
    strip_stopwords: bool = False,
) -> tuple[str, str]:
    """Return `(normalized_label, lemma_form)` deterministically."""
    worked = split_identifier(surface) if split_identifiers else surface
    norm = normalize_label(worked) if lowercase else re.sub(r"\s+", " ", worked).strip()
    toks = norm.split()
    if strip_stopwords and len(toks) > 1:
        filtered = [t for t in toks if t.lower() not in _STOPWORDS]
        if filtered:
            toks = filtered
            norm = " ".join(toks)
    lemma = " ".join(simple_lemma(t) for t in toks)
    return norm, lemma
