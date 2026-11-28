"""Fail-open observability & audit bridge for EAKG semantic & HITL layers (ADR-037)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

SCHEMA_VERSION = "1"

_DENYLIST_KEYS: frozenset[str] = frozenset(
    {
        "raw_body",
        "text",
        "quote",
        "surface_form",
        "definition",
        "section_text",
        "prompt",
        "response",
        "inline_texts",
    }
)

_METRIC_ATTR_ALLOWLIST: frozenset[str] = frozenset(
    {"stage_id", "extractor_id", "domain", "layer", "status"}
)


def _scrub(obj: object) -> object:
    if isinstance(obj, dict):
        return {
            str(k): _scrub(v)
            for k, v in obj.items()
            if str(k).lower() not in _DENYLIST_KEYS
        }
    if isinstance(obj, list):
        return [_scrub(x) for x in obj]
    return obj


def sha256_text(text: str) -> str:
    """Return hex SHA-256 of text for hash-only egress logging."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def emit_stage_envelope(
    stage_id: str,
    *,
    domain: str,
    layer: str,
    status: str = "ok",
    duration_ms: float | None = None,
    counts: dict[str, Any] | None = None,
    versions: dict[str, Any] | None = None,
    refs: dict[str, Any] | None = None,
    stream: str = "vocab.run_metrics",
    level: str = "INFO",
    **extra: object,
) -> dict[str, object]:
    """Emit a schema v1 stage envelope to stdlib logger; never raises."""
    record: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "ts": datetime.now(UTC).isoformat(),
        "stream": stream,
        "level": level,
        "event": "stage_end",
        "stage_id": stage_id,
        "status": status,
        "pipeline_run_id": None,
        "vocab_run_id": None,
        "obs_trace_id": None,
        "domain": domain,
        "layer": layer,
    }
    if duration_ms is not None:
        record["duration_ms"] = duration_ms
    if counts is not None:
        record["counts"] = _scrub(counts)
    if versions is not None:
        record["versions"] = _scrub(versions)
    if refs is not None:
        record["refs"] = _scrub(refs)
    for k, v in extra.items():
        if str(k).lower() not in _DENYLIST_KEYS:
            record[str(k)] = _scrub(v)
    try:
        line = json.dumps(record, ensure_ascii=False, default=str)
        logging.getLogger(stream).info(line)
    except Exception:  # noqa: BLE001
        pass
    return record


async def _record_metric_async(
    name: str, value: float, *, unit: str, attributes: dict[str, Any] | None
) -> None:
    try:
        from packages.common.providers.factory import get_telemetry_provider

        safe_attrs = {
            str(k): str(v)
            for k, v in (attributes or {}).items()
            if str(k) in _METRIC_ATTR_ALLOWLIST and v is not None
        }
        await get_telemetry_provider().record_metric(
            name, value, unit=unit, attributes=safe_attrs
        )
    except Exception:  # noqa: BLE001
        return


def record_semantic_metric(
    name: str,
    value: float,
    *,
    unit: str = "1",
    attributes: dict[str, Any] | None = None,
) -> None:
    """Best-effort Telemetry metric scheduling; skips if no loop is running."""
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(
            _record_metric_async(name, value, unit=unit, attributes=attributes)
        )
    except RuntimeError:
        return
    except Exception:  # noqa: BLE001
        return


async def _emit_audit_async(
    event_type: str,
    payload: dict[str, Any],
    *,
    user_id: str | None = None,
    session_id: str | None = None,
) -> None:
    try:
        from packages.common.providers.audit_sink import AuditEvent
        from packages.common.providers.factory import get_audit_sink_provider

        scrubbed = _scrub(payload)
        safe_payload = scrubbed if isinstance(scrubbed, dict) else {}
        await get_audit_sink_provider().emit(
            AuditEvent(
                event_id=str(uuid.uuid4()),
                event_type=event_type,
                user_id=user_id,
                session_id=session_id,
                payload=safe_payload,
            )
        )
    except Exception:  # noqa: BLE001
        return


def emit_semantic_audit(
    event_type: str,
    payload: dict[str, Any],
    *,
    user_id: str | None = None,
    session_id: str | None = None,
) -> None:
    """Fail-open, async-bridged AuditSink helper for governance and LLM egress."""
    try:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(
                _emit_audit_async(
                    event_type, payload, user_id=user_id, session_id=session_id
                )
            )
        except RuntimeError:
            asyncio.run(
                _emit_audit_async(
                    event_type, payload, user_id=user_id, session_id=session_id
                )
            )
    except Exception:  # noqa: BLE001
        return
