"""Shared SOP section loader and markdown splitter (prevents circular EAKG/Vocab deps)."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore
from packages.eakg.semantic.state import normalize_label

_HEADING = re.compile(r"^#{1,4}\s+(.+?)\s*#*\s*$")


def _section_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def split_markdown_sections(page_id: str, body: str) -> list[dict[str, Any]]:
    """Split markdown body into sections with stable keys, hashes, and char offsets."""
    lines = body.splitlines(keepends=True)
    sections: list[dict[str, Any]] = []
    current_title = "_preamble"
    buf: list[str] = []
    buf_start = 0
    cursor = 0

    def _flush(end_pos: int) -> None:
        raw = "".join(buf)
        stripped = raw.strip()
        if not stripped:
            return
        leading_ws = len(raw) - len(raw.lstrip())
        start_char = buf_start + leading_ws
        end_char = start_char + len(stripped)
        slug = normalize_label(current_title).replace(" ", "-") or "preamble"
        sections.append(
            {
                "page_id": page_id,
                "title": current_title,
                "section_key": f"{page_id}#{slug}",
                "text": stripped,
                "start_char": start_char,
                "end_char": end_char,
                "section_hash": _section_hash(f"{current_title}\n{stripped}"),
            }
        )

    for line in lines:
        m = _HEADING.match(line.strip())
        if m:
            _flush(cursor)
            current_title = m.group(1).strip()
            buf = []
            buf_start = cursor + len(line)
        else:
            if not buf:
                buf_start = cursor
            buf.append(line)
        cursor += len(line)
    _flush(cursor)
    return sections


def load_sop_sections(
    arts: AbstractEakgArtifactStore, space_keys: list[str] | None = None
) -> list[dict[str, Any]]:
    """Load crawled SOP sections from the artifact store."""
    manifest = arts.get_kv("docs.crawl_manifest")
    if not isinstance(manifest, dict):
        return []
    pages = manifest.get("pages")
    if not isinstance(pages, dict):
        return []
    sections: list[dict[str, Any]] = []
    for page_id, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        space = str(entry.get("space_key") or "")
        if space_keys and space not in space_keys:
            continue
        path = str(entry.get("path") or "")
        if not path:
            continue
        body = arts.get_sop_page(path)
        if not body:
            continue
        for sec in split_markdown_sections(str(page_id), body):
            sec["space_key"] = space
            sec["source_version"] = str(entry.get("version") or entry.get("source_version") or "")
            sections.append(sec)
    return sections
