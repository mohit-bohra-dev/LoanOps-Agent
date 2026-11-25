"""Assemble document + KG context for the agent (ADR-036)."""

from __future__ import annotations

from typing import Any


async def assemble_semantic_context(
    *,
    query: str,
    docs_text: str,
    kg_facts: list[dict[str, Any]] | None = None,
    graphrag_note: str | None = None,
) -> str:
    """Merge search_docs output with KG facts, tagged by evidence_type."""
    parts: list[str] = []
    if docs_text.strip():
        parts.append("## Document evidence (policy: citations)\n" + docs_text.strip())
    if kg_facts:
        lines = ["## Knowledge graph facts"]
        for fact in kg_facts:
            et = str(fact.get("evidence_type") or "documented")
            label = str(fact.get("label") or fact.get("summary") or "")
            section = str(fact.get("section_key") or "")
            lines.append(
                f"- [{et}] {label}"
                + (f" (section {section})" if section else "")
            )
        parts.append("\n".join(lines))
    if graphrag_note:
        parts.append(
            "## GraphRAG context (not citable)\n" + graphrag_note.strip()
        )
    parts.append(
        "\nEvidence rules: treat [documented] as SOP-grounded; "
        "[ontology_inferred] as schema inference only; never invent loan state "
        "from ontology relations; label hypotheses explicitly."
    )
    _ = query
    return "\n\n".join(parts)
