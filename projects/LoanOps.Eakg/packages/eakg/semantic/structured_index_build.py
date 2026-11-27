"""Build ``semantic.structured_index.{domain}`` from RepoInterface + OpenAPI.

Corroboration consumer: ``structured_vocab.run_structured_corroboration``.
No SourceAdapter framework — one function, existing artifact store only.
"""

from __future__ import annotations

from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, content_hash_payload
from packages.eakg.models import utc_now_iso


def _index_key(domain: str) -> str:
    return f"semantic.structured_index.{domain}"


def _resolve_repos(params: dict[str, Any]) -> list[str]:
    """Explicit repository_ids win; else domain_source_rule prefix via registry."""
    raw = params.get("repository_ids")
    if isinstance(raw, list) and raw:
        return [str(x) for x in raw if str(x).strip()]
    rule = str(params.get("domain_source_rule") or "").strip()
    if not rule:
        return []
    try:
        from packages.eakg.runtime import eakg_runtime

        reg, _shard, _arts = eakg_runtime()
        return [
            r.repository_id
            for r in reg.list_active("dev")
            if r.repository_id.startswith(rule)
        ]
    except Exception:  # noqa: BLE001 — registry optional in unit tests
        return []


def _locator_from_op(op: dict[str, Any]) -> dict[str, Any]:
    evs = op.get("evidence")
    if isinstance(evs, list) and evs:
        first = evs[0] if isinstance(evs[0], dict) else {}
        return {
            "file": str(first.get("file_path") or ""),
            "line": int(first.get("line_start") or 0),
        }
    return {}


def _symbols_from_interface(
    iface: dict[str, Any], repository_id: str
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    commit = str(iface.get("commit_sha") or "")
    for op in iface.get("operations") or []:
        if not isinstance(op, dict):
            continue
        loc = _locator_from_op(op)
        key = str(op.get("key") or op.get("operation_key") or "")
        controller = str(op.get("controller") or "")
        action = str(op.get("action") or "")
        for name, kind in (
            (key, "operation_key"),
            (controller, "controller"),
            (action, "action"),
        ):
            if not name:
                continue
            out.append(
                {
                    "name": name,
                    "source_type": "roslyn_symbol",
                    "source_id": f"{repository_id}:{kind}:{name}",
                    "repository_id": repository_id,
                    "source_version": commit,
                    "locator": loc,
                    "kind": kind,
                }
            )
    return out


def _from_openapi(
    spec: dict[str, Any], repository_id: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    symbols: list[dict[str, Any]] = []
    enums: list[dict[str, Any]] = []
    raw_paths = spec.get("paths")
    paths: dict[str, Any] = raw_paths if isinstance(raw_paths, dict) else {}
    for path, methods in paths.items():
        if not isinstance(methods, dict):
            continue
        for method, op in methods.items():
            if not isinstance(op, dict):
                continue
            oid = str(op.get("operationId") or "")
            if not oid:
                continue
            pointer = f"#/paths/{path}/{method}/operationId"
            symbols.append(
                {
                    "name": oid,
                    "source_type": "openapi_schema",
                    "source_id": oid,
                    "repository_id": repository_id,
                    "locator": {"pointer": pointer},
                    "kind": "operationId",
                }
            )
    schemas = (
        (spec.get("components") or {}).get("schemas")
        if isinstance(spec.get("components"), dict)
        else {}
    )
    if not isinstance(schemas, dict):
        schemas = {}
    for name, schema in schemas.items():
        if not isinstance(schema, dict):
            continue
        pointer = f"#/components/schemas/{name}"
        symbols.append(
            {
                "name": str(name),
                "source_type": "openapi_schema",
                "source_id": str(name),
                "repository_id": repository_id,
                "locator": {"pointer": pointer},
                "kind": "schema",
            }
        )
        enum_vals = schema.get("enum")
        if isinstance(enum_vals, list) and enum_vals:
            enums.append(
                {
                    "name": str(name),
                    "values": [str(v) for v in enum_vals],
                    "source_type": "openapi_schema",
                    "source_id": str(name),
                    "repository_id": repository_id,
                    "locator": {"pointer": pointer},
                }
            )
    return symbols, enums


def build_structured_index(params: dict[str, Any]) -> dict[str, Any]:
    """Populate ``semantic.structured_index.{domain}`` from EAKG artifacts."""
    domain = str(params.get("domain") or "").strip()
    if not domain:
        return {"status": "failed", "error": "domain required", "written": False}

    arts: AbstractEakgArtifactStore = params["_arts"]
    environment = str(params.get("environment") or "dev")
    repos = _resolve_repos(params)
    if not repos:
        return {
            "status": "no_repos",
            "domain": domain,
            "written": False,
            "symbols": 0,
            "enums": 0,
        }

    symbols: list[dict[str, Any]] = []
    enums: list[dict[str, Any]] = []
    repos_used: list[str] = []

    for rid in repos:
        iface = arts.get_interface(rid)
        if isinstance(iface, dict):
            symbols.extend(_symbols_from_interface(iface, rid))
            repos_used.append(rid)
        spec, _ptr = arts.get_openapi_spec(rid, environment)
        if isinstance(spec, dict):
            s, e = _from_openapi(spec, rid)
            symbols.extend(s)
            enums.extend(e)
            if rid not in repos_used:
                repos_used.append(rid)

    payload: dict[str, Any] = {
        "domain": domain,
        "symbols": symbols,
        "enums": enums,
        "repositories": repos_used,
        "built_at": utc_now_iso(),
    }
    chash = content_hash_payload({"symbols": symbols, "enums": enums})
    payload["content_hash"] = chash

    existing = arts.get_kv(_index_key(domain))
    if (
        isinstance(existing, dict)
        and str(existing.get("content_hash") or "") == chash
    ):
        return {
            "status": "ok",
            "domain": domain,
            "written": False,
            "unchanged": True,
            "symbols": len(symbols),
            "enums": len(enums),
            "repositories": repos_used,
            "content_hash": chash,
        }

    dry_run = bool(params.get("dry_run") or False)
    if not dry_run:
        arts.put_kv(_index_key(domain), payload)
    return {
        "status": "ok",
        "domain": domain,
        "written": not dry_run,
        "unchanged": False,
        "symbols": len(symbols),
        "enums": len(enums),
        "repositories": repos_used,
        "content_hash": chash,
    }
