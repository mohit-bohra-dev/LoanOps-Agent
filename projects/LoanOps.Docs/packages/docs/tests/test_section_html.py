"""Unit tests for Confluence export_view HTML section/link helpers."""

from __future__ import annotations

from packages.docs.section_html import (
    extract_section_links,
    slugify_heading,
    split_html_sections,
)

_PAGE_ID = "12345"

_FIXTURE_HTML = """
<p>Intro paragraph before any heading.</p>
<h1 id="overview">Overview</h1>
<p>See <a href="/wiki/spaces/SC/pages/67890/Other+Page">Other Page</a> for details.</p>
<h2>Sub Topic</h2>
<p>
  Same page link: <a href="#overview">back to top</a>.
  Also an attachment <a href="/download/attachments/12345/file.pdf">file</a>
  and <a href="mailto:test@example.com">email</a>.
</p>
<h1>Second Section</h1>
<p>Bare pages link <a href="pages/11111/Something">Something</a>.</p>
"""


def test_slugify_heading_basics() -> None:
    assert slugify_heading("Sub Topic") == "sub-topic"
    assert slugify_heading("  Weird!! Title_123  ") == "weird-title-123"
    assert slugify_heading("") == "section"
    assert len(slugify_heading("x" * 200)) == 80


def test_split_html_sections_root_and_headings() -> None:
    sections = split_html_sections(_FIXTURE_HTML, page_id=_PAGE_ID)

    assert [s["section_key"] for s in sections] == [
        "12345#root",
        "12345#overview",
        "12345#sub-topic",
        "12345#second-section",
    ]

    root = sections[0]
    assert root["anchor"] == "root"
    assert root["level"] == 0
    assert root["heading_path"] == []
    assert "Intro paragraph" in root["html"]

    overview = sections[1]
    assert overview["heading"] == "Overview"
    assert overview["anchor"] == "overview"  # from id= attribute
    assert overview["level"] == 1
    assert overview["heading_path"] == ["Overview"]
    assert "Other Page" in overview["html"]

    sub_topic = sections[2]
    assert sub_topic["heading"] == "Sub Topic"
    assert sub_topic["level"] == 2
    # Nested under Overview since h2 > h1.
    assert sub_topic["heading_path"] == ["Overview", "Sub Topic"]

    second = sections[3]
    assert second["heading"] == "Second Section"
    assert second["level"] == 1
    # New h1 pops the h2/h1 stack entries — breadcrumb resets.
    assert second["heading_path"] == ["Second Section"]


def test_split_html_sections_no_headings_returns_single_root() -> None:
    sections = split_html_sections("<p>Just text, no headings.</p>", page_id="999")
    assert len(sections) == 1
    assert sections[0]["section_key"] == "999#root"
    assert "Just text" in sections[0]["html"]


def test_extract_section_links_cross_page() -> None:
    sections = split_html_sections(_FIXTURE_HTML, page_id=_PAGE_ID)
    overview = next(s for s in sections if s["anchor"] == "overview")

    links = extract_section_links(overview["html"], from_section_key=overview["section_key"])
    assert len(links) == 1
    link = links[0]
    assert link["from_section_key"] == "12345#overview"
    assert link["to_page_id"] == "67890"
    assert link["to_anchor"] is None
    assert link["anchor_text"] == "Other Page"
    assert "Other Page" in link["evidence_snippet"]


def test_extract_section_links_same_page_and_skips_attachment_and_mailto() -> None:
    sections = split_html_sections(_FIXTURE_HTML, page_id=_PAGE_ID)
    sub_topic = next(s for s in sections if s["anchor"] == "sub-topic")

    links = extract_section_links(sub_topic["html"], from_section_key=sub_topic["section_key"])
    # Attachment + mailto links must be skipped; only the same-page anchor remains.
    assert len(links) == 1
    link = links[0]
    assert link["to_page_id"] is None
    assert link["to_anchor"] == "overview"
    assert link["anchor_text"] == "back to top"


def test_extract_section_links_bare_pages_path() -> None:
    sections = split_html_sections(_FIXTURE_HTML, page_id=_PAGE_ID)
    second = next(s for s in sections if s["anchor"] == "second-section")

    links = extract_section_links(second["html"], from_section_key=second["section_key"])
    assert len(links) == 1
    assert links[0]["to_page_id"] == "11111"
    assert links[0]["anchor_text"] == "Something"


def test_extract_section_links_evidence_limit_truncates() -> None:
    long_href = "/wiki/spaces/SC/pages/555/Page"
    padding = "word " * 200
    html = f'<p>{padding}<a href="{long_href}">link</a>{padding}</p>'
    links = extract_section_links(html, from_section_key="k#root", evidence_limit=40)
    assert len(links) == 1
    assert len(links[0]["evidence_snippet"]) <= 40
