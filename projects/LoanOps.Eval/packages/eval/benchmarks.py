"""Deterministic EAKG Graph vs Flat RAG token-savings benchmark.

Runs zero-LLM-cost, reproducible token comparisons using ``tiktoken`` against
EAKG scale fixtures (e.g. ``data/eakg/fixtures/scale-small``) and persists JSON
reports under ``data/eval/benchmarks/`` for the Eval Portal Benchmarks UI.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml
from pydantic import BaseModel, Field

DEFAULT_BENCHMARK_DIR = Path("data/eval/benchmarks")
DEFAULT_FIXTURE_ROOT = Path("data/eakg/fixtures")
_TOKENIZER_NAME = "cl100k_base"
_WORD_RE = re.compile(r"[a-z0-9]+")


class BenchmarkQueryResult(BaseModel):
    """Per-query comparison between flat catalog baseline and graph-scoped retrieval."""

    id: str
    query: str
    kind: str = "general"
    application_id: str | None = None
    expected_public_ids: list[str] = Field(default_factory=list)
    baseline_tokens: int
    graph_tokens: int
    tokens_saved: int
    savings_pct: float
    reduction_ratio: float
    baseline_hit: bool
    graph_hit: bool
    baseline_ops_returned: int = 0
    graph_ops_returned: int = 0
    baseline_payload_chars: int = 0
    graph_payload_chars: int = 0


class KindBreakdown(BaseModel):
    """Aggregated token-savings stats for a single query kind."""

    kind: str
    queries: int
    avg_baseline_tokens: float
    avg_graph_tokens: float
    savings_pct: float
    reduction_ratio: float
    baseline_hit_rate: float
    graph_hit_rate: float


class BenchmarkSummary(BaseModel):
    """Top-level aggregate metrics for a benchmark report."""

    total_queries: int
    avg_baseline_tokens: float
    avg_graph_tokens: float
    p95_baseline_tokens: int
    p95_graph_tokens: int
    total_baseline_tokens: int
    total_graph_tokens: int
    total_tokens_saved: int
    savings_pct: float
    reduction_ratio: float
    baseline_hit_rate: float
    graph_hit_rate: float
    cost_saved_per_1k_usd: float


class GraphBenchmarkReport(BaseModel):
    """Saved benchmark report JSON schema."""

    report_id: str
    name: str
    created_at: str
    fixture: str
    tokenizer: str = _TOKENIZER_NAME
    mode: str = "deterministic_context_tokens"
    input_price_per_1m_usd: float = 2.5
    corpus_apps: int = 0
    corpus_operations: int = 0
    summary: BenchmarkSummary
    by_kind: list[KindBreakdown] = Field(default_factory=list)
    items: list[BenchmarkQueryResult] = Field(default_factory=list)


def _count_tokens(text: str) -> tuple[int, str]:
    """Count tokens using tiktoken cl100k_base (fallback: ceil(len/4))."""
    try:
        import tiktoken

        enc = tiktoken.get_encoding(_TOKENIZER_NAME)
        return len(enc.encode(text)), _TOKENIZER_NAME
    except Exception:  # noqa: BLE001
        return max(1, math.ceil(len(text) / 4)) if text else 0, "char_div_4"


def _p95(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(0.95 * len(ordered)) - 1))
    return ordered[idx]


def _tokenize_words(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(text.lower()) if len(w) >= 2}


def _load_fixture_registry(fixture_dir: Path) -> list[dict[str, Any]]:
    reg_path = fixture_dir / "repositories.yaml"
    if not reg_path.is_file():
        return []
    raw = yaml.safe_load(reg_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        repos = raw.get("repositories")
        if isinstance(repos, list):
            return [r for r in repos if isinstance(r, dict)]
    return []


def _load_operations(fixture_dir: Path) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Extract compact operation records from fixture OpenAPI JSON specs."""
    specs_dir = fixture_dir / "specs"
    all_ops: list[dict[str, Any]] = []
    by_app: dict[str, list[dict[str, Any]]] = defaultdict(list)

    if not specs_dir.is_dir():
        return all_ops, by_app

    for spec_path in sorted(specs_dir.glob("*.openapi.json")):
        app_id = spec_path.name.replace(".openapi.json", "")
        data = json.loads(spec_path.read_text(encoding="utf-8"))
        paths = data.get("paths") or {}
        if not isinstance(paths, dict):
            continue
        for route, methods in paths.items():
            if not isinstance(methods, dict):
                continue
            for method, op in methods.items():
                if not isinstance(op, dict):
                    continue
                op_id = str(op.get("operationId") or f"{method}_{route}")
                public_id = f"{app_id}:{op_id}"
                params = [
                    str(p.get("name"))
                    for p in (op.get("parameters") or [])
                    if isinstance(p, dict) and p.get("name")
                ]
                record: dict[str, Any] = {
                    "public_id": public_id,
                    "application_id": app_id,
                    "operation_id": op_id,
                    "method": method.upper(),
                    "path": route,
                    "summary": str(op.get("summary") or ""),
                    "description": str(op.get("description") or ""),
                    "parameters": params,
                    "tags": [str(t) for t in (op.get("tags") or [])],
                }
                all_ops.append(record)
                by_app[app_id].append(record)
    return all_ops, by_app


def _load_benchmark_queries(fixture_dir: Path, max_queries: int | None = None) -> list[dict[str, Any]]:
    path = fixture_dir / "api_discovery_benchmark.jsonl"
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        rows.append(json.loads(line))
        if max_queries is not None and len(rows) >= max_queries:
            break
    return rows


def _resolve_target_app(query: str, repos: list[dict[str, Any]]) -> str | None:
    """Resolve an application_id from query text using registry app names/ids."""
    q_low = query.lower()
    for repo in repos:
        app_id = str(repo.get("application_id") or repo.get("repository_id") or "")
        app_name = str(repo.get("application") or "")
        if app_name and app_name.lower() in q_low:
            return app_id
        if app_id and app_id.lower() in q_low:
            return app_id
    return None


def _score_op(query_words: set[str], op: dict[str, Any]) -> int:
    haystack = " ".join(
        [
            str(op.get("operation_id") or ""),
            str(op.get("summary") or ""),
            str(op.get("description") or ""),
            str(op.get("path") or ""),
            " ".join(str(t) for t in (op.get("tags") or [])),
        ]
    ).lower()
    score = 0
    for word in query_words:
        if word in haystack:
            score += 3 if word in str(op.get("operation_id") or "").lower() else 1
    return score


def _build_flat_baseline_payload(all_ops: list[dict[str, Any]]) -> str:
    """Flat baseline: un-scoped full OpenAPI operation catalog serialized to JSON."""
    return json.dumps(all_ops, separators=(",", ":"))


def _build_graph_subgraph_payload(
    query: str,
    repos: list[dict[str, Any]],
    all_ops: list[dict[str, Any]],
    by_app: dict[str, list[dict[str, Any]]],
    *,
    top_k: int = 3,
) -> tuple[str, list[dict[str, Any]]]:
    """Graph treatment: scope to resolved app node, then select top-k op nodes."""
    app_id = _resolve_target_app(query, repos)
    candidates = by_app.get(app_id, all_ops) if app_id else all_ops
    q_words = _tokenize_words(query)
    scored = sorted(
        candidates,
        key=lambda op: (_score_op(q_words, op), op["public_id"]),
        reverse=True,
    )
    selected = scored[:top_k]
    compact = [
        {
            "id": op["public_id"],
            "m": op["method"],
            "p": op["path"],
            "s": op["summary"],
            "params": op["parameters"],
        }
        for op in selected
    ]
    return json.dumps({"app": app_id, "ops": compact}, separators=(",", ":")), selected


def run_eakg_token_benchmark(
    fixture_dir: Path,
    *,
    fixture_name: str | None = None,
    max_queries: int | None = None,
    input_price_per_1m_usd: float = 2.5,
) -> GraphBenchmarkReport:
    """Execute deterministic flat-catalog vs EAKG-subgraph token benchmark."""
    repos = _load_fixture_registry(fixture_dir)
    all_ops, by_app = _load_operations(fixture_dir)
    queries = _load_benchmark_queries(fixture_dir, max_queries=max_queries)

    if not queries:
        raise ValueError(f"No benchmark queries found in {fixture_dir / 'api_discovery_benchmark.jsonl'}")

    baseline_payload = _build_flat_baseline_payload(all_ops)
    baseline_tokens_static, tokenizer_used = _count_tokens(baseline_payload)
    baseline_ids = {str(op["public_id"]) for op in all_ops}
    baseline_chars = len(baseline_payload)

    items: list[BenchmarkQueryResult] = []
    by_kind_buckets: dict[str, list[BenchmarkQueryResult]] = defaultdict(list)

    for row in queries:
        q_text = str(row.get("query") or "")
        kind = str(row.get("kind") or "general")
        expected = [str(x) for x in (row.get("expected_public_ids") or [])]

        graph_payload, selected_ops = _build_graph_subgraph_payload(
            q_text,
            repos,
            all_ops,
            by_app,
            top_k=3,
        )
        graph_tokens, _ = _count_tokens(graph_payload)
        selected_ids = {str(op["public_id"]) for op in selected_ops}

        saved = max(0, baseline_tokens_static - graph_tokens)
        pct = round((saved / baseline_tokens_static) * 100.0, 2) if baseline_tokens_static > 0 else 0.0
        ratio = round(baseline_tokens_static / graph_tokens, 2) if graph_tokens > 0 else 0.0

        baseline_hit = bool(expected) and all(eid in baseline_ids for eid in expected)
        graph_hit = bool(expected) and all(eid in selected_ids for eid in expected)

        item = BenchmarkQueryResult(
            id=str(row.get("id") or f"q-{len(items)}"),
            query=q_text,
            kind=kind,
            application_id=str(row.get("application_id")) if row.get("application_id") else None,
            expected_public_ids=expected,
            baseline_tokens=baseline_tokens_static,
            graph_tokens=graph_tokens,
            tokens_saved=saved,
            savings_pct=pct,
            reduction_ratio=ratio,
            baseline_hit=baseline_hit,
            graph_hit=graph_hit,
            baseline_ops_returned=len(all_ops),
            graph_ops_returned=len(selected_ops),
            baseline_payload_chars=baseline_chars,
            graph_payload_chars=len(graph_payload),
        )
        items.append(item)
        by_kind_buckets[kind].append(item)

    n = len(items)
    total_base = sum(i.baseline_tokens for i in items)
    total_graph = sum(i.graph_tokens for i in items)
    total_saved = max(0, total_base - total_graph)
    avg_base = round(total_base / n, 1)
    avg_graph = round(total_graph / n, 1)
    savings_pct = round((total_saved / total_base) * 100.0, 2) if total_base > 0 else 0.0
    ratio = round(total_base / total_graph, 2) if total_graph > 0 else 0.0
    base_hit_rate = round(sum(1 for i in items if i.baseline_hit) / n, 4)
    graph_hit_rate = round(sum(1 for i in items if i.graph_hit) / n, 4)
    cost_saved_per_1k = round(((avg_base - avg_graph) * 1000.0 / 1_000_000.0) * input_price_per_1m_usd, 4)

    by_kind: list[KindBreakdown] = []
    for kind_name, bucket in sorted(by_kind_buckets.items()):
        bn = len(bucket)
        kb = sum(i.baseline_tokens for i in bucket)
        kg = sum(i.graph_tokens for i in bucket)
        ks = max(0, kb - kg)
        by_kind.append(
            KindBreakdown(
                kind=kind_name,
                queries=bn,
                avg_baseline_tokens=round(kb / bn, 1),
                avg_graph_tokens=round(kg / bn, 1),
                savings_pct=round((ks / kb) * 100.0, 2) if kb > 0 else 0.0,
                reduction_ratio=round(kb / kg, 2) if kg > 0 else 0.0,
                baseline_hit_rate=round(sum(1 for i in bucket if i.baseline_hit) / bn, 4),
                graph_hit_rate=round(sum(1 for i in bucket if i.graph_hit) / bn, 4),
            )
        )

    now = datetime.now(timezone.utc)
    label = fixture_name or fixture_dir.name
    report_id = f"bench-{now.strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:6]}"
    return GraphBenchmarkReport(
        report_id=report_id,
        name=f"EAKG Graph vs Flat Catalog ({label})",
        created_at=now.isoformat(),
        fixture=label,
        tokenizer=tokenizer_used,
        input_price_per_1m_usd=input_price_per_1m_usd,
        corpus_apps=len(by_app),
        corpus_operations=len(all_ops),
        summary=BenchmarkSummary(
            total_queries=n,
            avg_baseline_tokens=avg_base,
            avg_graph_tokens=avg_graph,
            p95_baseline_tokens=_p95([i.baseline_tokens for i in items]),
            p95_graph_tokens=_p95([i.graph_tokens for i in items]),
            total_baseline_tokens=total_base,
            total_graph_tokens=total_graph,
            total_tokens_saved=total_saved,
            savings_pct=savings_pct,
            reduction_ratio=ratio,
            baseline_hit_rate=base_hit_rate,
            graph_hit_rate=graph_hit_rate,
            cost_saved_per_1k_usd=cost_saved_per_1k,
        ),
        by_kind=by_kind,
        items=items,
    )


def save_benchmark_report(
    report: GraphBenchmarkReport,
    *,
    out_dir: Path = DEFAULT_BENCHMARK_DIR,
) -> Path:
    """Persist benchmark report JSON to disk."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{report.report_id}.json"
    path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return path


def list_benchmark_reports(*, out_dir: Path = DEFAULT_BENCHMARK_DIR) -> list[GraphBenchmarkReport]:
    """Load all saved benchmark reports sorted newest-first."""
    if not out_dir.is_dir():
        return []
    reports: list[GraphBenchmarkReport] = []
    for path in sorted(out_dir.glob("*.json"), reverse=True):
        try:
            reports.append(GraphBenchmarkReport.model_validate_json(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return reports


def load_benchmark_report(
    report_id: str,
    *,
    out_dir: Path = DEFAULT_BENCHMARK_DIR,
) -> GraphBenchmarkReport | None:
    """Load a single benchmark report by ID."""
    if not re.fullmatch(r"[A-Za-z0-9._-]+", report_id):
        return None
    path = out_dir / f"{report_id}.json"
    if not path.is_file():
        return None
    try:
        return GraphBenchmarkReport.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def list_available_fixtures(*, root: Path = DEFAULT_FIXTURE_ROOT) -> list[str]:
    """Return fixture directory names that contain api_discovery_benchmark.jsonl."""
    if not root.is_dir():
        return []
    found: list[str] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / "api_discovery_benchmark.jsonl").is_file():
            found.append(child.name)
    return found
