"""Split Confluence export_view HTML into sections and capture hyperlinks.

Pure-stdlib (``re`` + ``html.unescape``) helpers — no BeautifulSoup dependency
is declared by ``loanops-common`` or ``loanops-docs``, so this module sticks
to the regex-based fallback called out by the originating spec.

``packages.docs.section_html`` re-exports this module's public API so Docs
consumers can import from either location. ``policy_source.py`` (also in
``loanops-common``) imports directly from here rather than from
``packages.docs`` to avoid a circular project dependency (``loanops-docs``
already depends on ``loanops-common``).
"""

from __future__ import annotations

import html as _html
import re
from typing import TypedDict

_HEADING_RE = re.compile(r"<h([1-6])\b([^>]*)>(.*?)</h\1>", re.IGNORECASE | re.DOTALL)
_ID_ATTR_RE = re.compile(r"""\bid\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_SLUG_RE = re.compile(r"[^a-z0-9]+")

_LINK_RE = re.compile(
    r"""<a\s+[^>]*?href\s*=\s*(["'])(?P<href>.*?)\1[^>]*>(?P<text>.*?)</a>""",
    re.IGNORECASE | re.DOTALL,
)
_PAGE_ID_RE = re.compile(r"(?:^|/)pages/(\d+)(?:/|$)", re.IGNORECASE)
_ATTACHMENT_EXT_RE = re.compile(
    r"\.(?:pdf|docx?|xlsx?|pptx?|png|jpe?g|gif|zip|csv)(?:[?#]|$)", re.IGNORECASE
)


class Section(TypedDict):
    """One heading-delimited slice of a Confluence page's export_view HTML."""

    section_key: str
    anchor: str
    heading: str
    level: int
    html: str
    heading_path: list[str]


class SectionLink(TypedDict):
    """A hyperlink found inside a single section's HTML."""

    from_section_key: str
    to_page_id: str | None
    to_anchor: str | None
    anchor_text: str
    evidence_snippet: str


def slugify_heading(text: str) -> str:
    """Lowercase, collapse non-alphanumerics to ``-``, cap at 80 chars."""
    slug = _SLUG_RE.sub("-", text.lower()).strip("-")
    return slug[:80] or "section"


def _strip_tags(fragment: str) -> str:
    return _html.unescape(_TAG_RE.sub(" ", fragment)).strip()


def split_html_sections(html: str, *, page_id: str) -> list[Section]:
    """Split ``html`` on h1-h6 headings into a flat, ordered list of sections.

    Content before the first heading (if any) becomes a ``root`` section with
    ``anchor="root"`` and ``section_key=f"{page_id}#root"``. Each subsequent
    section spans from its heading tag up to (but not including) the next
    heading tag of any level. ``heading_path`` is the breadcrumb of ancestor
    heading text built from a level-aware stack (shallower/equal levels pop
    off the stack before the current heading is pushed).
    """
    matches = list(_HEADING_RE.finditer(html))

    first_start = matches[0].start() if matches else len(html)
    sections: list[Section] = [
        {
            "section_key": f"{page_id}#root",
            "anchor": "root",
            "heading": "",
            "level": 0,
            "html": html[:first_start],
            "heading_path": [],
        }
    ]

    stack: list[tuple[int, str]] = []
    seen_anchors: set[str] = {"root"}
    for index, match in enumerate(matches):
        level = int(match.group(1))
        attrs = match.group(2)
        heading_text = _strip_tags(match.group(3))

        id_match = _ID_ATTR_RE.search(attrs)
        anchor = id_match.group(1) if id_match else slugify_heading(heading_text)
        base_anchor = anchor
        suffix = 2
        while anchor in seen_anchors:
            anchor = f"{base_anchor}-{suffix}"
            suffix += 1
        seen_anchors.add(anchor)

        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, heading_text))
        heading_path = [heading for _, heading in stack]

        start = match.start()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(html)

        sections.append(
            {
                "section_key": f"{page_id}#{anchor}",
                "anchor": anchor,
                "heading": heading_text,
                "level": level,
                "html": html[start:end],
                "heading_path": heading_path,
            }
        )

    return sections


def _is_attachment(href: str) -> bool:
    lower = href.lower()
    if "/attachments/" in lower:
        return True
    return bool(_ATTACHMENT_EXT_RE.search(lower))


def extract_section_links(
    section_html: str, *, from_section_key: str, evidence_limit: int = 300
) -> list[SectionLink]:
    """Find ``<a href=...>`` links inside one section's HTML.

    Recognizes Confluence page links (``/spaces/XX/pages/12345/Title``,
    ``/wiki/spaces/.../pages/12345``, bare ``pages/12345``) and same-page
    ``#anchor`` links. Skips ``mailto:``/``javascript:`` links and obvious
    attachment links. ``evidence_snippet`` is the surrounding text (tags
    stripped) centered on the link, truncated to ``evidence_limit`` chars.
    """
    links: list[SectionLink] = []
    for match in _LINK_RE.finditer(section_html):
        href = _html.unescape(match.group("href")).strip()
        if not href:
            continue
        lower_href = href.lower()
        if lower_href.startswith(("mailto:", "javascript:")):
            continue
        if _is_attachment(href):
            continue

        path_part, _, fragment = href.partition("#")
        page_match = _PAGE_ID_RE.search(path_part)

        to_page_id: str | None
        to_anchor: str | None
        if page_match:
            to_page_id = page_match.group(1)
            to_anchor = fragment or None
        elif not path_part and fragment:
            to_page_id = None
            to_anchor = fragment
        else:
            # Not a recognizable Confluence page/anchor link — skip (e.g.
            # external site, absolute non-Confluence URL).
            continue

        anchor_text = _strip_tags(match.group("text"))

        half = max(evidence_limit // 2, 1)
        snippet_start = max(0, match.start() - half)
        snippet_end = min(len(section_html), match.end() + half)
        evidence_snippet = _strip_tags(section_html[snippet_start:snippet_end])[:evidence_limit]

        links.append(
            {
                "from_section_key": from_section_key,
                "to_page_id": to_page_id,
                "to_anchor": to_anchor,
                "anchor_text": anchor_text,
                "evidence_snippet": evidence_snippet,
            }
        )

    return links
