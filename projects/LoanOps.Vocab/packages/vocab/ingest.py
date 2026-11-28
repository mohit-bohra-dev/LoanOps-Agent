"""Multi-source deterministic document ingestion with exact locators & char offsets."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.semantic.sections import load_sop_sections, split_markdown_sections
from packages.vocab.models import DocumentSegment, SourceType

_DDL_TABLE = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW)\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z0-9_.\"']+)",
    re.IGNORECASE,
)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _repo_root() -> Path:
    here = Path(__file__).resolve()
    for base in [Path.cwd(), *here.parents]:
        if (base / "pyproject.toml").is_file() and (base / "projects").is_dir():
            return base
    return Path.cwd()


class DocumentIngestionService:
    """Ingest SOP Markdown, Confluence cache, PDF/DOCX, OpenAPI, SQL DDL, and inline text."""

    def __init__(self, arts: AbstractEakgArtifactStore | None = None) -> None:
        self._arts = arts

    def _store(self) -> AbstractEakgArtifactStore:
        if self._arts is None:
            self._arts = get_eakg_artifact_store()
        return self._arts

    def ingest_markdown(
        self,
        doc_id: str,
        body: str,
        *,
        source_type: SourceType = "markdown_doc",
        space_key: str = "",
        source_version: str = "",
    ) -> list[DocumentSegment]:
        segments: list[DocumentSegment] = []
        for idx, sec in enumerate(split_markdown_sections(doc_id, body)):
            segments.append(
                DocumentSegment(
                    doc_id=doc_id,
                    segment_id=f"{sec['section_key']}#{idx}",
                    source_type=source_type,
                    title=str(sec.get("title") or ""),
                    section_key=str(sec.get("section_key") or ""),
                    space_key=space_key,
                    source_version=source_version,
                    locator={
                        "doc_id": doc_id,
                        "page_id": doc_id,
                        "section_key": str(sec.get("section_key") or ""),
                    },
                    text=str(sec.get("text") or ""),
                    start_char=int(sec.get("start_char") or 0),
                    end_char=int(sec.get("end_char") or 0),
                    section_hash=str(sec.get("section_hash") or ""),
                )
            )
        return segments

    def ingest_confluence_cache(
        self,
        *,
        space_keys: list[str] | None = None,
        max_sections: int = 50,
    ) -> list[DocumentSegment]:
        arts = self._store()
        raw_sections = load_sop_sections(arts, space_keys)[:max_sections]
        out: list[DocumentSegment] = []
        for idx, sec in enumerate(raw_sections):
            page_id = str(sec.get("page_id") or "")
            skey = str(sec.get("section_key") or f"{page_id}#{idx}")
            text = str(sec.get("text") or "")
            out.append(
                DocumentSegment(
                    doc_id=page_id,
                    segment_id=skey,
                    source_type="confluence_page",
                    title=str(sec.get("title") or ""),
                    section_key=skey,
                    space_key=str(sec.get("space_key") or ""),
                    source_version=str(sec.get("source_version") or ""),
                    locator={
                        "page_id": page_id,
                        "section_key": skey,
                    },
                    text=text,
                    start_char=int(sec.get("start_char") or 0),
                    end_char=int(sec.get("end_char") or 0),
                    section_hash=str(sec.get("section_hash") or _hash(text)),
                )
            )
        return out

    def ingest_binary_doc(self, path: Path) -> list[DocumentSegment]:
        """Ingest PDF or DOCX via MarkItDown into markdown DocumentSegments."""
        from markitdown import MarkItDown

        suffix = path.suffix.lower()
        source_type: SourceType = "pdf_doc" if suffix == ".pdf" else "docx_doc"
        md = MarkItDown()
        result = md.convert(str(path))
        text = str(getattr(result, "text_content", None) or getattr(result, "markdown", "") or "")
        return self.ingest_markdown(path.stem, text, source_type=source_type)

    def ingest_openapi(self, doc_id: str, raw_text: str) -> list[DocumentSegment]:
        """Parse OpenAPI JSON/YAML into segments with JSON-pointer locators."""
        try:
            spec = json.loads(raw_text)
        except json.JSONDecodeError:
            spec = yaml.safe_load(raw_text)
        if not isinstance(spec, dict):
            return []

        segments: list[DocumentSegment] = []
        paths = spec.get("paths")
        if isinstance(paths, dict):
            for path_key, methods in paths.items():
                if not isinstance(methods, dict):
                    continue
                for method, op in methods.items():
                    if not isinstance(op, dict):
                        continue
                    op_id = str(op.get("operationId") or "")
                    summary = str(op.get("summary") or "")
                    desc = str(op.get("description") or "")
                    lines = [x for x in (op_id, summary, desc) if x]
                    if not lines:
                        continue
                    text = "\n".join(lines)
                    pointer = f"#/paths/{path_key}/{method}"
                    segments.append(
                        DocumentSegment(
                            doc_id=doc_id,
                            segment_id=f"{doc_id}:{method}:{path_key}",
                            source_type="openapi_spec",
                            title=op_id or f"{method.upper()} {path_key}",
                            section_key=pointer,
                            locator={"doc_id": doc_id, "pointer": pointer},
                            text=text,
                            start_char=0,
                            end_char=len(text),
                            section_hash=_hash(text),
                        )
                    )

        components = spec.get("components")
        schemas = components.get("schemas") if isinstance(components, dict) else None
        if isinstance(schemas, dict):
            for name, schema in schemas.items():
                if not isinstance(schema, dict):
                    continue
                desc = str(schema.get("description") or "")
                props = schema.get("properties")
                prop_lines: list[str] = []
                if isinstance(props, dict):
                    for pname, pinfo in props.items():
                        pdesc = str(pinfo.get("description") or "") if isinstance(pinfo, dict) else ""
                        prop_lines.append(f"{pname}: {pdesc}".strip(": "))
                enum_vals = schema.get("enum")
                if isinstance(enum_vals, list) and enum_vals:
                    prop_lines.append("Enum values: " + ", ".join(str(v) for v in enum_vals))
                text = "\n".join([str(name), desc, *prop_lines]).strip()
                pointer = f"#/components/schemas/{name}"
                segments.append(
                    DocumentSegment(
                        doc_id=doc_id,
                        segment_id=f"{doc_id}:schema:{name}",
                        source_type="openapi_spec",
                        title=str(name),
                        section_key=pointer,
                        locator={"doc_id": doc_id, "pointer": pointer},
                        text=text,
                        start_char=0,
                        end_char=len(text),
                        section_hash=_hash(text),
                    )
                )
        return segments

    def ingest_sql_ddl(self, doc_id: str, ddl_text: str) -> list[DocumentSegment]:
        """Split SQL/DDL script into per-statement segments with line & char offsets."""
        segments: list[DocumentSegment] = []
        cursor = 0
        for idx, stmt in enumerate(ddl_text.split(";")):
            raw_len = len(stmt) + 1
            stripped = stmt.strip()
            if not stripped:
                cursor += raw_len
                continue
            leading = len(stmt) - len(stmt.lstrip())
            start_char = cursor + leading
            end_char = start_char + len(stripped)
            line_no = ddl_text[:start_char].count("\n") + 1
            m = _DDL_TABLE.search(stripped)
            title = m.group(1).strip('"`') if m else f"statement_{idx + 1}"
            segments.append(
                DocumentSegment(
                    doc_id=doc_id,
                    segment_id=f"{doc_id}#stmt_{idx + 1}",
                    source_type="sql_ddl",
                    title=title,
                    section_key=f"{doc_id}#L{line_no}",
                    locator={"doc_id": doc_id, "line": line_no, "table": title},
                    text=stripped,
                    start_char=start_char,
                    end_char=end_char,
                    section_hash=_hash(stripped),
                )
            )
            cursor += raw_len
        return segments

    def ingest_inline_texts(self, items: list[dict[str, str]]) -> list[DocumentSegment]:
        """Ingest ad-hoc inline text payloads from API/UI."""
        segments: list[DocumentSegment] = []
        for idx, item in enumerate(items):
            doc_id = str(item.get("doc_id") or f"inline-{idx + 1}")
            text = str(item.get("text") or "")
            if not text.strip():
                continue
            fmt = str(item.get("format") or "markdown").lower()
            if fmt == "openapi":
                segments.extend(self.ingest_openapi(doc_id, text))
            elif fmt == "sql":
                segments.extend(self.ingest_sql_ddl(doc_id, text))
            else:
                segments.extend(self.ingest_markdown(doc_id, text, source_type="inline_text"))
        return segments

    def ingest(
        self,
        *,
        source_types: list[str],
        space_keys: list[str] | None = None,
        max_sections: int = 50,
        inline_texts: list[dict[str, str]] | None = None,
    ) -> list[DocumentSegment]:
        """Ingest all requested enterprise sources into normalized DocumentSegments."""
        segments: list[DocumentSegment] = []
        wanted = set(source_types)

        if "confluence_page" in wanted or "sop_page" in wanted:
            segments.extend(
                self.ingest_confluence_cache(space_keys=space_keys, max_sections=max_sections)
            )

        root = _repo_root()
        if "markdown_doc" in wanted or "sop_page" in wanted:
            sops_dir = root / "data" / "sops"
            if sops_dir.is_dir():
                for md_path in sorted(sops_dir.glob("*.md")):
                    if len(segments) >= max_sections:
                        break
                    body = md_path.read_text(encoding="utf-8", errors="replace")
                    segments.extend(
                        self.ingest_markdown(md_path.stem, body, source_type="sop_page")
                    )

        if "sql_ddl" in wanted:
            sql_dir = root / "projects" / "LoanOps.Vocab" / "packages" / "vocab" / "sql"
            if sql_dir.is_dir():
                for sql_path in sorted(sql_dir.glob("*.sql")):
                    segments.extend(
                        self.ingest_sql_ddl(
                            sql_path.stem, sql_path.read_text(encoding="utf-8", errors="replace")
                        )
                    )

        if inline_texts:
            segments.extend(self.ingest_inline_texts(inline_texts))

        return segments[:max_sections]

    def list_available_sources(self) -> dict[str, Any]:
        """Inventory available Confluence spaces, local SOPs, and DDL files."""
        arts = self._store()
        spaces: dict[str, int] = {}
        manifest = arts.get_kv("docs.crawl_manifest")
        if isinstance(manifest, dict) and isinstance(manifest.get("pages"), dict):
            for entry in manifest["pages"].values():
                if isinstance(entry, dict):
                    sk = str(entry.get("space_key") or "default")
                    spaces[sk] = spaces.get(sk, 0) + 1

        root = _repo_root()
        local_sops: list[str] = []
        sops_dir = root / "data" / "sops"
        if sops_dir.is_dir():
            local_sops = sorted(p.name for p in sops_dir.glob("*.md"))

        return {
            "confluence_spaces": [{"space_key": k, "page_count": v} for k, v in sorted(spaces.items())],
            "local_sops": local_sops,
            "supported_source_types": [
                "sop_page",
                "confluence_page",
                "markdown_doc",
                "pdf_doc",
                "docx_doc",
                "openapi_spec",
                "sql_ddl",
                "inline_text",
            ],
        }
