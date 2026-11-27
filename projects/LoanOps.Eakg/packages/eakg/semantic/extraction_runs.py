"""Persist vocabulary extractor outputs for offline analysis (not steward queue)."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore
from packages.eakg.semantic.eval_metrics import Grade, strict_precision_at_k
from packages.eakg.semantic.state import normalize_label

EXTRACTOR_VERSION = "vocabulary-v2"
_DEFAULT_REL = Path("data") / "eval" / "semantic" / "extraction_runs"


def default_runs_root() -> Path:
    """Repo-root ``data/eval/semantic/extraction_runs`` (cwd-independent)."""
    here = Path(__file__).resolve()
    candidates = [Path.cwd(), *here.parents]
    # Editable layout: .../LoanOps-Agent/projects/LoanOps.Eakg/packages/eakg/semantic/
    if len(here.parents) > 5:
        candidates.insert(0, here.parents[5])
    for base in candidates:
        if (base / "pyproject.toml").is_file() or (base / "data" / "eval").is_dir():
            return base / _DEFAULT_REL
    return Path.cwd() / _DEFAULT_REL


def new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{secrets.token_hex(3)}"


def _run_kv_key(domain: str, run_id: str) -> str:
    return f"semantic.vocab_extraction_run.{domain}.{run_id}"


def _runs_index_key(domain: str) -> str:
    return f"semantic.vocab_extraction_runs.{domain}"


def candidate_to_record(
    cand: dict[str, Any],
    *,
    extractor: str,
    extractor_version: str = EXTRACTOR_VERSION,
) -> dict[str, Any]:
    """Flatten one candidate into a JSONL analysis record."""
    evidence_raw = cand.get("evidence")
    evidence: list[Any] = evidence_raw if isinstance(evidence_raw, list) else []
    first: dict[str, Any] = (
        evidence[0] if evidence and isinstance(evidence[0], dict) else {}
    )
    loc_raw = first.get("locator")
    locator: dict[str, Any] = loc_raw if isinstance(loc_raw, dict) else {}
    page_id = str(
        first.get("page_id") or locator.get("page_id") or first.get("source_id") or ""
    )
    section_key = str(first.get("section_key") or locator.get("section_key") or "")
    label = str(cand.get("pref_label") or cand.get("label") or "")
    return {
        "extractor": extractor,
        "extractor_version": extractor_version,
        "label": label,
        "normalized_label": str(
            cand.get("normalized_label") or normalize_label(label)
        ),
        "kind": str(cand.get("kind") or "concept"),
        "page_id": page_id,
        "section_key": section_key,
        "quote": str(first.get("quote") or ""),
        "definition": str(cand.get("definition") or ""),
        "alt_labels": list(cand.get("alt_labels") or []),
        "label_generated": bool(cand.get("label_generated") or False),
        "composite_score": float(cand.get("composite_score") or 0.0),
        "source": str(cand.get("source") or extractor),
    }


def compare_run_to_gold(
    labels: list[str],
    grades: dict[str, Grade],
    *,
    k: int = 50,
) -> dict[str, Any]:
    """Gold hit count + strict precision@K for analysis summaries."""
    norms = [normalize_label(x) for x in labels if str(x).strip()]
    gold_norms = {normalize_label(k) for k in grades if grades.get(k) in {"term", "near-term"}}
    # grades keys may already be normalized
    if not gold_norms:
        gold_norms = {
            str(k).strip().lower()
            for k, g in grades.items()
            if g in {"term", "near-term"}
        }
    hits = sorted({n for n in norms if n in gold_norms or n in grades})
    strict_labels = [n for n in norms]
    return {
        "gold_hit_count": len(hits),
        "gold_hits": hits,
        "n_labels": len(norms),
        "n_gold": len(gold_norms) if gold_norms else len(grades),
        "strict_precision_at_50": strict_precision_at_k(strict_labels, grades, k=k),
    }


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_extraction_run(
    *,
    domain: str,
    structural: list[dict[str, Any]],
    llm: list[dict[str, Any]],
    arts: AbstractEakgArtifactStore | None = None,
    run_id: str | None = None,
    runs_root: Path | None = None,
    page_ids: list[str] | None = None,
    section_count: int = 0,
    prompt_version: str = "",
    scoring_version: str = "",
    extractor_version: str = EXTRACTOR_VERSION,
    params_snapshot: dict[str, Any] | None = None,
    gold_grades: dict[str, Grade] | None = None,
) -> dict[str, Any]:
    """Write meta/JSONL/summary under runs_root and optionally index in KV."""
    rid = run_id or new_run_id()
    root = Path(runs_root) if runs_root is not None else default_runs_root()
    run_dir = root / domain / rid
    run_dir.mkdir(parents=True, exist_ok=True)

    struct_rows = [
        candidate_to_record(c, extractor="structural", extractor_version=extractor_version)
        for c in structural
    ]
    llm_rows = [
        candidate_to_record(c, extractor="llm", extractor_version=extractor_version)
        for c in llm
    ]
    _write_jsonl(run_dir / "structural.jsonl", struct_rows)
    _write_jsonl(run_dir / "llm.jsonl", llm_rows)

    created_at = datetime.now(timezone.utc).isoformat()
    meta: dict[str, Any] = {
        "run_id": rid,
        "domain": domain,
        "created_at": created_at,
        "prompt_version": prompt_version,
        "scoring_version": scoring_version,
        "extractor_version": extractor_version,
        "section_count": section_count,
        "page_ids": list(page_ids or []),
        "params": params_snapshot or {},
        "counts": {
            "structural": len(struct_rows),
            "llm": len(llm_rows),
        },
    }
    (run_dir / "meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    all_labels = [r["normalized_label"] for r in struct_rows + llm_rows]
    gold = gold_grades or {}
    gold_cmp = compare_run_to_gold(all_labels, gold) if gold else {
        "gold_hit_count": 0,
        "gold_hits": [],
        "n_labels": len(all_labels),
        "n_gold": 0,
        "strict_precision_at_50": 0.0,
    }
    summary: dict[str, Any] = {
        "run_id": rid,
        "domain": domain,
        "counts": meta["counts"],
        "by_extractor": {
            "structural": len(struct_rows),
            "llm": len(llm_rows),
        },
        "gold": gold_cmp,
    }
    (run_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    rel_path = (
        Path("data") / "eval" / "semantic" / "extraction_runs" / domain / rid
    ).as_posix()
    blob = {
        "run_id": rid,
        "domain": domain,
        "created_at": created_at,
        "path": rel_path,
        "meta": meta,
        "summary": summary,
    }
    if arts is not None:
        arts.put_kv(_run_kv_key(domain, rid), blob)
        index = arts.get_kv(_runs_index_key(domain))
        runs = (
            list(index.get("runs") or [])
            if isinstance(index, dict) and isinstance(index.get("runs"), list)
            else []
        )
        runs.append({"run_id": rid, "created_at": created_at, "path": rel_path})
        arts.put_kv(_runs_index_key(domain), {"runs": runs})

    return {
        "run_id": rid,
        "path": str(run_dir),
        "rel_path": rel_path,
        "summary": summary,
        "meta": meta,
    }


def load_run_labels(run_dir: Path) -> list[str]:
    """Load normalized labels from structural + llm JSONL in a run directory."""
    labels: list[str] = []
    for name in ("structural.jsonl", "llm.jsonl"):
        path = run_dir / name
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if isinstance(row, dict):
                labels.append(str(row.get("normalized_label") or row.get("label") or ""))
    return labels


def latest_run_dir(domain: str, *, runs_root: Path | None = None) -> Path | None:
    root = Path(runs_root) if runs_root is not None else default_runs_root()
    domain_dir = root / domain
    if not domain_dir.is_dir():
        return None
    subs = [p for p in domain_dir.iterdir() if p.is_dir()]
    if not subs:
        return None
    return sorted(subs, key=lambda p: p.name)[-1]
