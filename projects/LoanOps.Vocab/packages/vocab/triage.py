"""Deterministic rule-based advisory layer triage for vocabulary candidates (ADR-037)."""

from __future__ import annotations

import re

from packages.eakg.semantic.metadata import canonical_metadata_fields
from packages.vocab.models import CandidateEvidence, TriageHint, VocabCandidateRecord

# Extend canonical/section fields from metadata.py with common SOP document-control attributes.
_SOP_METADATA_ALIASES: dict[str, str] = {
    "effective date": "effective_date",
    "approval date": "effective_date",
    "approved by": "owner",
    "document owner": "owner",
    "process owner": "owner",
    "authority": "authority",
    "document maintenance": "document_maintenance",
    "applicable laws": "applicable_laws",
    "applicable regulations": "applicable_laws",
    "last reviewed": "effective_date",
    "review date": "effective_date",
    "revision history": "version",
}


def _build_metadata_lexicon() -> dict[str, str]:
    lex: dict[str, str] = dict(_SOP_METADATA_ALIASES)
    for row in canonical_metadata_fields():
        name = row["name"].replace("_", " ").strip().lower()
        lex[name] = row["role"]
        lex[row["name"].strip().lower()] = row["role"]
    return lex


_METADATA_LEXICON: dict[str, str] = _build_metadata_lexicon()

_STOP_VERBS: frozenset[str] = frozenset(
    {
        "create",
        "update",
        "delete",
        "select",
        "click",
        "enter",
        "submit",
        "open",
        "close",
        "view",
        "check",
        "verify",
        "review",
        "add",
        "remove",
        "edit",
        "save",
    }
)

_SPREADSHEET_REF_RE = re.compile(r"^column\s+[a-z]{1,2}\b", re.IGNORECASE)
_MARKDOWN_BOLD_ONLY_RE = re.compile(r"^\*\*[^*]+\*\*$")
_TRAILING_COLON_RE = re.compile(r"^(?:\*\*)?.+?:\s*(?:\*\*)?$")

_CLAUSE_VERB_RE = re.compile(
    r"\b(not\s+allowed|disabled|analyze\s+the|change\s+the\s+status|select\s+the|"
    r"has\s+contacted|must\s+not|shall\s+not|cannot\s+be|do\s+not|is\s+required\s+to)\b",
    re.IGNORECASE,
)

_THRESHOLD_RE = re.compile(
    r"(=\s*\$[0-9]|past\s+[0-9]+\s+days|between\s+\S+\s+and\s+\S+)",
    re.IGNORECASE,
)

_ORG_ROLE_RE = re.compile(
    r"\b(dept\.?|department|avp|vp|svp|manager|supervisor|team|unit|agency|committee)\b",
    re.IGNORECASE,
)

_HEADER_SECTION_KEYS = frozenset({"_preamble", "header", "metadata"})


def _strip_markdown(text: str) -> str:
    return text.strip().strip("*").strip().rstrip(":").strip()


def classify_candidate(label: str, evidence: list[CandidateEvidence]) -> TriageHint:
    """Advisory layer classification using deterministic rules (ADR-037).

    Returns a ``TriageHint`` only — never mutates promotion status or layer.
    """
    raw = label.strip()
    cleaned = _strip_markdown(raw)
    lower = cleaned.lower()

    # 1. Metadata field (exact lexicon match — checked before markdown noise so **Authority:** matches)
    if lower in _METADATA_LEXICON:
        role = _METADATA_LEXICON[lower]
        return TriageHint(
            suggested_layer="metadata",
            triage_reason=f"Matches canonical metadata field role '{role}'",
            metadata_role=role,
            rule_confidence=1.0,
            source="rules",
        )

    # 2. Metadata structural (trailing colon header or preamble/header locator)
    if _TRAILING_COLON_RE.match(raw):
        return TriageHint(
            suggested_layer="metadata",
            triage_reason="Trailing-colon structural header pattern",
            metadata_role="structural_header",
            rule_confidence=0.8,
            source="rules",
        )

    section_keys = [
        str(ev.locator.get("section_key", "")).lower()
        for ev in evidence
        if ev.locator.get("section_key")
    ]
    if section_keys and all(k in _HEADER_SECTION_KEYS for k in section_keys):
        return TriageHint(
            suggested_layer="metadata",
            triage_reason="Extracted exclusively from document header/preamble section",
            metadata_role="structural_header",
            rule_confidence=0.8,
            source="rules",
        )

    # 3. Noise (markdown bold-wrapped headings, spreadsheet refs, bare generic verbs or <=2 chars)
    if _MARKDOWN_BOLD_ONLY_RE.match(raw):
        return TriageHint(
            suggested_layer="noise",
            triage_reason="Markdown bold-wrapped heading/fragment",
            rule_confidence=0.8,
            source="rules",
        )

    if _SPREADSHEET_REF_RE.match(cleaned):
        return TriageHint(
            suggested_layer="noise",
            triage_reason="Spreadsheet column reference",
            rule_confidence=1.0,
            source="rules",
        )

    if len(cleaned) <= 2 or lower in _STOP_VERBS:
        return TriageHint(
            suggested_layer="noise",
            triage_reason="Bare generic verb or ultra-short token",
            rule_confidence=0.8,
            source="rules",
        )

    # 4. Process rule (word count > 6 with conditional/prohibition/action verbs, or threshold)
    words = cleaned.split()
    if len(words) > 6 and _CLAUSE_VERB_RE.search(cleaned):
        return TriageHint(
            suggested_layer="process_rule",
            triage_reason="Long clause (>6 words) containing conditional/prohibition/action verb",
            rule_confidence=0.8,
            source="rules",
        )

    if _THRESHOLD_RE.search(cleaned):
        return TriageHint(
            suggested_layer="process_rule",
            triage_reason="Contains numeric threshold or range expression",
            rule_confidence=0.8,
            source="rules",
        )

    # Also catch shorter prohibition/action clauses if they clearly contain a rule verb phrase
    if len(words) >= 5 and _CLAUSE_VERB_RE.search(cleaned):
        return TriageHint(
            suggested_layer="process_rule",
            triage_reason="Clause containing prohibition or action-rule phrase",
            rule_confidence=0.75,
            source="rules",
        )

    # 5. Vocabulary (default)
    if _ORG_ROLE_RE.search(cleaned):
        return TriageHint(
            suggested_layer="vocabulary",
            triage_reason="Organization or role concept",
            rule_confidence=0.8,
            source="rules",
        )

    return TriageHint(
        suggested_layer="vocabulary",
        triage_reason="Default domain concept heuristic (noun phrase, no rule/metadata signal)",
        rule_confidence=0.6,
        source="rules",
    )


def classify_candidates(candidates: list[VocabCandidateRecord]) -> None:
    """Populate `triage` on each candidate in-place."""
    for cand in candidates:
        cand.triage = classify_candidate(cand.pref_label, cand.evidence)
