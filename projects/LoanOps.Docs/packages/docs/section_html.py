"""Split Confluence export_view HTML into sections and capture hyperlinks.

The implementation lives in ``packages.common.html_sections`` so that
``packages.common.providers.policy_source`` (also in ``loanops-common``) can
use it without ``loanops-common`` depending on ``loanops-docs`` (which would
invert the project dependency graph — ``loanops-docs`` already depends on
``loanops-common``; see ``scripts/check_project_refs.py``). This module
re-exports the same public API for Docs-side consumers and tests.
"""

from __future__ import annotations

from packages.common.html_sections import (
    Section,
    SectionLink,
    extract_section_links,
    slugify_heading,
    split_html_sections,
)

__all__ = [
    "Section",
    "SectionLink",
    "extract_section_links",
    "slugify_heading",
    "split_html_sections",
]
