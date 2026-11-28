"""4-stream structured observability, Telemetry/Audit bridges, and strict redaction (ADR-037)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import traceback
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

SCHEMA_VERSION = "1"

StreamName = Literal["vocab.app", "vocab.run_metrics", "vocab.eval", "vocab.debug_trace"]
LogLevel = Literal["DEBUG", "INFO", "WARN", "ERROR"]

DENYLIST_KEYS: frozenset[str] = frozenset(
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

TELEMETRY_ATTR_ALLOWLIST: frozenset[str] = frozenset(
    {"stage_id", "extractor_id", "domain", "layer", "status"}
)

_LEVEL_MAP: dict[str, int] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARN": logging.WARNING,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
}

_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")


def scrub_pii(text: str) -> str:
    """Redact SSN, email, and phone patterns from log strings."""
    s = _SSN_RE.sub("[REDACTED_SSN]", text)
    s = _EMAIL_RE.sub("[REDACTED_EMAIL]", s)
    s = _PHONE_RE.sub("[REDACTED_PHONE]", s)
    return s


def _scrub_payload(obj: object) -> object:
    """Recursively drop denylisted content keys and scrub PII patterns."""
    if isinstance(obj, str):
        return scrub_pii(obj)
    if isinstance(obj, dict):
        return {
            str(k): _scrub_payload(v)
            for k, v in obj.items()
            if str(k).lower() not in DENYLIST_KEYS
        }
    if isinstance(obj, list):
        return [_scrub_payload(x) for x in obj]
    return obj


def format_error(exc: BaseException) -> dict[str, str]:
    """Format an exception into a bounded, scrubbed error object (no traceback)."""
    return {
        "class": type(exc).__name__,
        "message": scrub_pii(str(exc))[:200],
    }


def default_vocab_log_dir() -> Path:
    """Default daily JSONL directory under ``logs/vocab/{YYYY-MM-DD}``."""
    return Path("logs") / "vocab" / datetime.now(UTC).strftime("%Y-%m-%d")


@dataclass
class ObsContext:
    """Correlation context carried across stages of a vocabulary or semantic run."""

    pipeline_run_id: str | None = None
    vocab_run_id: str | None = None
    obs_trace_id: str | None = None
    domain: str = ""
    layer: str = "vocabulary"
    context: Literal["run", "eval"] = "run"
    debug: bool = False


@dataclass
class StageState:
    """Mutable stage outcome populated inside ``VocabObservability.stage()``."""

    status: str = "ok"
    counts: dict[str, Any] = field(default_factory=dict)
    versions: dict[str, Any] = field(default_factory=dict)
    refs: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)
    level: LogLevel | None = None


def _safe_metric_attrs(attributes: dict[str, Any] | None) -> dict[str, str]:
    if not attributes:
        return {}
    return {
        str(k): str(v)
        for k, v in attributes.items()
        if str(k) in TELEMETRY_ATTR_ALLOWLIST and v is not None
    }


async def _record_metric_async(
    name: str,
    value: float,
    *,
    unit: str = "1",
    attributes: dict[str, Any] | None = None,
) -> None:
    try:
        from packages.common.providers.factory import get_telemetry_provider

        await get_telemetry_provider().record_metric(
            name, value, unit=unit, attributes=_safe_metric_attrs(attributes)
        )
    except Exception:  # noqa: BLE001 — fail-open
        return


def record_metric_best_effort(
    name: str,
    value: float,
    *,
    unit: str = "1",
    attributes: dict[str, Any] | None = None,
) -> None:
    """Mirror a metric to TelemetryProvider if an event loop is running; never raise."""
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(
            _record_metric_async(name, value, unit=unit, attributes=attributes)
        )
    except RuntimeError:
        return
    except Exception:  # noqa: BLE001 — fail-open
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

        scrubbed = _scrub_payload(payload)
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
    except Exception:  # noqa: BLE001 — fail-open
        return


def emit_audit(
    event_type: str,
    payload: dict[str, Any],
    *,
    user_id: str | None = None,
    session_id: str | None = None,
) -> None:
    """Fail-open, async-bridged AuditSink helper for governance and LLM egress events."""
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
    except Exception:  # noqa: BLE001 — fail-open
        return


class VocabObservability:
    """Separated 4-stream JSONL + logger observability sink (fail-open)."""

    def __init__(
        self,
        log_dir: Path | None = None,
        *,
        debug_trace: bool = False,
        use_default_log_dir: bool = True,
    ) -> None:
        if log_dir is not None:
            self.log_dir: Path | None = log_dir
        elif use_default_log_dir:
            self.log_dir = default_vocab_log_dir()
        else:
            self.log_dir = None
        self.debug_trace = debug_trace
        self._loggers: dict[str, logging.Logger] = {
            "vocab.app": logging.getLogger("vocab.app"),
            "vocab.run_metrics": logging.getLogger("vocab.run_metrics"),
            "vocab.eval": logging.getLogger("vocab.eval"),
            "vocab.debug_trace": logging.getLogger("vocab.debug_trace"),
        }

    def emit(
        self,
        stream: StreamName,
        event: str,
        *,
        level: LogLevel = "INFO",
        ctx: ObsContext | None = None,
        stage_id: str | None = None,
        status: str | None = None,
        duration_ms: float | None = None,
        counts: dict[str, Any] | None = None,
        versions: dict[str, Any] | None = None,
        refs: dict[str, Any] | None = None,
        error: dict[str, str] | None = None,
        **fields: object,
    ) -> dict[str, object]:
        """Emit a schema v1 envelope to logger and JSONL; never raises."""
        debug_enabled = self.debug_trace or (ctx.debug if ctx is not None else False)
        if stream == "vocab.debug_trace" and not debug_enabled:
            return {}

        effective_level: str = level
        if ctx is not None and ctx.context == "eval" and stream == "vocab.app" and level == "INFO":
            effective_level = "DEBUG"

        extra_fields = dict(fields)
        domain = ctx.domain if ctx is not None else extra_fields.pop("domain", None)
        layer = ctx.layer if ctx is not None else extra_fields.pop("layer", "vocabulary")

        record: dict[str, object] = {
            "schema_version": SCHEMA_VERSION,
            "ts": datetime.now(UTC).isoformat(),
            "stream": stream,
            "level": effective_level,
            "event": event,
            "stage_id": stage_id,
            "status": status,
            "pipeline_run_id": ctx.pipeline_run_id if ctx is not None else None,
            "vocab_run_id": ctx.vocab_run_id if ctx is not None else None,
            "obs_trace_id": ctx.obs_trace_id if ctx is not None else None,
            "domain": domain,
            "layer": layer,
        }
        if duration_ms is not None:
            record["duration_ms"] = duration_ms
        if counts is not None:
            record["counts"] = _scrub_payload(counts)
        if versions is not None:
            record["versions"] = _scrub_payload(versions)
        if refs is not None:
            record["refs"] = _scrub_payload(refs)
        if error is not None:
            record["error"] = _scrub_payload(error)
        for k, v in extra_fields.items():
            if str(k).lower() in DENYLIST_KEYS:
                continue
            record[str(k)] = _scrub_payload(v)

        try:
            line = json.dumps(record, ensure_ascii=False, default=str)
            self._loggers[stream].log(_LEVEL_MAP.get(effective_level, logging.INFO), line)
            if self.log_dir is not None:
                self.log_dir.mkdir(parents=True, exist_ok=True)
                fname = stream.replace(".", "_") + ".jsonl"
                with (self.log_dir / fname).open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
        except Exception:  # noqa: BLE001 — observability must be fail-open
            pass
        return record

    @contextmanager
    def stage(
        self,
        ctx: ObsContext,
        stage_id: str,
        *,
        emit_start: bool = False,
        stream: StreamName = "vocab.run_metrics",
        extractor_id: str | None = None,
    ) -> Iterator[StageState]:
        """Measure stage duration, emit ``stage_end``/``stage_fail``, and mirror metrics."""
        state = StageState()
        if emit_start:
            self.emit(
                "vocab.app",
                "stage_start",
                level="INFO",
                ctx=ctx,
                stage_id=stage_id,
                status="started",
            )
        t0 = time.perf_counter()
        try:
            yield state
        except Exception as exc:
            dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            err = format_error(exc)
            self.emit(
                "vocab.app",
                "stage_fail",
                level="ERROR",
                ctx=ctx,
                stage_id=stage_id,
                status="failed",
                duration_ms=dur_ms,
                counts=state.counts or None,
                versions=state.versions or None,
                refs=state.refs or None,
                error=err,
            )
            if self.debug_trace or ctx.debug:
                self.emit(
                    "vocab.debug_trace",
                    "stage_traceback",
                    level="DEBUG",
                    ctx=ctx,
                    stage_id=stage_id,
                    status="failed",
                    traceback=scrub_pii(traceback.format_exc())[:2000],
                )
            record_metric_best_effort(
                "vocab.stage.duration_ms",
                dur_ms,
                unit="ms",
                attributes={
                    "stage_id": stage_id,
                    "extractor_id": extractor_id,
                    "domain": ctx.domain,
                    "layer": ctx.layer,
                    "status": "failed",
                },
            )
            raise
        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        level: LogLevel = state.level or ("WARN" if state.status == "warn" else "INFO")
        self.emit(
            stream,
            "stage_end",
            level=level,
            ctx=ctx,
            stage_id=stage_id,
            status=state.status,
            duration_ms=dur_ms,
            counts=state.counts or None,
            versions=state.versions or None,
            refs=state.refs or None,
            error=None,
            **state.extra,
        )
        attrs = {
            "stage_id": stage_id,
            "extractor_id": extractor_id,
            "domain": ctx.domain,
            "layer": ctx.layer,
            "status": state.status,
        }
        record_metric_best_effort("vocab.stage.duration_ms", dur_ms, unit="ms", attributes=attrs)
        if "output" in state.counts and isinstance(state.counts["output"], (int, float)):
            record_metric_best_effort(
                "vocab.stage.output_count",
                float(state.counts["output"]),
                unit="1",
                attributes=attrs,
            )
