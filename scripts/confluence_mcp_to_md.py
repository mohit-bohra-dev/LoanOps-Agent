"""Convert Atlassian MCP getConfluenceContent JSON dumps into crawl-ready markdown.

Usage:
  uv run python scripts/confluence_mcp_to_md.py <raw_json_or_dir> [--out DIR]

Expects each JSON file to contain MCP envelope with page id/title/body markdown.
Writes `{page_id}_{slug}.md` with YAML frontmatter for crawl_cache + copies to
skill dir when --also DIR is set.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path
from typing import Any


def _slug(title: str) -> str:
    s = re.sub(r"[^\w\s-]", "", title.lower(), flags=re.UNICODE)
    s = re.sub(r"[-\s]+", "-", s).strip("-")
    return (s or "page")[:60]


def _unwrap(payload: Any) -> dict[str, Any]:
    if isinstance(payload, dict) and "data" in payload and isinstance(payload["data"], dict):
        return payload["data"]
    if isinstance(payload, dict):
        return payload
    raise ValueError("expected JSON object")


def _body_markdown(data: dict[str, Any]) -> str:
    body = data.get("body")
    if isinstance(body, dict):
        val = body.get("value") or body.get("markdown") or body.get("storage")
        if isinstance(val, str):
            return val
    for key in ("markdown", "content", "text"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def convert_one(
    data: dict[str, Any],
    out_dir: Path,
    *,
    space_key: str = "SC",
    parent_id: str = "",
) -> Path | None:
    page_id = str(data.get("id") or data.get("content_id") or "")
    title = str(data.get("title") or page_id or "untitled")
    if not page_id:
        return None
    version = ""
    ver = data.get("version") or (data.get("metadata") or {}).get("version")
    if isinstance(ver, dict):
        version = str(ver.get("number") or "")
    elif ver is not None:
        version = str(ver)
    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    source_url = str(
        data.get("url")
        or meta.get("url")
        or f"https://pennymac.atlassian.net/wiki/spaces/{space_key}/pages/{page_id}"
    )
    pid = parent_id or str(data.get("parentId") or data.get("parent_id") or "")
    body = _body_markdown(data).strip()
    fm = (
        "---\n"
        f"title: {title}\n"
        f'version: "{version}"\n'
        f"space_key: {space_key}\n"
        f"confluence_page_id: {page_id}\n"
        f"parent_id: {pid}\n"
        f"source_url: {source_url}\n"
        "---\n\n"
    )
    name = f"{page_id}_{_slug(title)}.md"
    path = out_dir / name
    path.write_text(fm + body + ("\n" if body else ""), encoding="utf-8")
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("inputs", nargs="+", help="JSON file(s) or directories")
    ap.add_argument(
        "--out",
        default="data/pipeline_store/Postgres/sop_page_cache/SC/escrow-management",
    )
    ap.add_argument("--also", default="confluence/escrow-management")
    ap.add_argument("--space-key", default="SC")
    ap.add_argument("--parents", default="confluence/escrow-management/pages_index.json")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    also = Path(args.also) if args.also else None
    if also:
        also.mkdir(parents=True, exist_ok=True)

    parents: dict[str, str] = {}
    ppath = Path(args.parents)
    if ppath.is_file():
        idx = json.loads(ppath.read_text(encoding="utf-8"))
        for p in idx.get("pages") or []:
            if isinstance(p, dict) and p.get("id"):
                parents[str(p["id"])] = str(p.get("parentId") or "")

    files: list[Path] = []
    for raw in args.inputs:
        p = Path(raw)
        if p.is_dir():
            files.extend(sorted(p.glob("*.json")))
        elif p.is_file():
            files.append(p)

    written = 0
    for f in files:
        try:
            payload = json.loads(f.read_text(encoding="utf-8"))
            data = _unwrap(payload)
            page_id = str(data.get("id") or "")
            path = convert_one(
                data,
                out_dir,
                space_key=args.space_key,
                parent_id=parents.get(page_id, ""),
            )
            if path is None:
                print(f"skip {f.name}: no id")
                continue
            if also:
                shutil.copy2(path, also / path.name)
            written += 1
            print(f"ok {path.name}")
        except Exception as exc:  # noqa: BLE001
            print(f"fail {f}: {exc}")
    print(f"written={written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
