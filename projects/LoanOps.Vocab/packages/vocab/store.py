"""Dual-backend VocabStore (ADR-027 pattern: local file/JSONL + Postgres DDL)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Protocol

from packages.eakg.pipeline_layout import postgres_dir, resolve_file_shard_dir
from packages.vocab.models import (
    DocumentSegment,
    VocabCandidateRecord,
    VocabPresetRecord,
    VocabRunRecord,
)


class AbstractVocabStore(Protocol):
    """Storage contract for vocabulary extraction runs, candidates, presets, and evals."""

    def ensure_schema(self) -> None: ...
    def save_preset(self, preset: VocabPresetRecord) -> VocabPresetRecord: ...
    def list_presets(self) -> list[VocabPresetRecord]: ...
    def get_preset(self, preset_id: str) -> VocabPresetRecord | None: ...
    def save_run(self, run: VocabRunRecord) -> None: ...
    def get_run(self, run_id: str) -> VocabRunRecord | None: ...
    def list_runs(self, *, domain: str | None = None, limit: int = 50) -> list[VocabRunRecord]: ...
    def save_run_segments(self, run_id: str, segments: list[DocumentSegment]) -> None: ...
    def load_run_segments(self, run_id: str) -> list[DocumentSegment]: ...
    def save_run_candidates(self, run_id: str, candidates: list[VocabCandidateRecord]) -> None: ...
    def load_run_candidates(self, run_id: str) -> list[VocabCandidateRecord]: ...
    def save_eval_run(self, eval_id: str, payload: dict[str, object]) -> None: ...
    def list_eval_runs(self, *, domain: str | None = None) -> list[dict[str, object]]: ...


def default_vocab_store_root() -> Path:
    """Resolve local Postgres-mirror vocab directory under data/pipeline_store/Postgres/vocab."""
    return postgres_dir(resolve_file_shard_dir("")) / "vocab"


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


class FileVocabStore:
    """Deterministic zero-credential local file/JSONL store for `make demo` and tests."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else default_vocab_store_root()
        self.presets_dir = self.root / "presets"
        self.runs_dir = self.root / "runs"
        self.evals_dir = self.root / "evals"

    def ensure_schema(self) -> None:
        self.presets_dir.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.evals_dir.mkdir(parents=True, exist_ok=True)

    def save_preset(self, preset: VocabPresetRecord) -> VocabPresetRecord:
        self.ensure_schema()
        path = self.presets_dir / f"{preset.preset_id}.json"
        _atomic_write_text(path, preset.model_dump_json(indent=2) + "\n")
        return preset

    def list_presets(self) -> list[VocabPresetRecord]:
        if not self.presets_dir.is_dir():
            return []
        out: list[VocabPresetRecord] = []
        for path in sorted(self.presets_dir.glob("*.json")):
            out.append(VocabPresetRecord.model_validate_json(path.read_text(encoding="utf-8")))
        return sorted(out, key=lambda p: p.name.lower())

    def get_preset(self, preset_id: str) -> VocabPresetRecord | None:
        path = self.presets_dir / f"{preset_id}.json"
        if not path.is_file():
            return None
        return VocabPresetRecord.model_validate_json(path.read_text(encoding="utf-8"))

    def save_run(self, run: VocabRunRecord) -> None:
        self.ensure_schema()
        run_dir = self.runs_dir / run.run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(run_dir / "run.json", run.model_dump_json(indent=2) + "\n")

    def get_run(self, run_id: str) -> VocabRunRecord | None:
        path = self.runs_dir / run_id / "run.json"
        if not path.is_file():
            return None
        return VocabRunRecord.model_validate_json(path.read_text(encoding="utf-8"))

    def list_runs(self, *, domain: str | None = None, limit: int = 50) -> list[VocabRunRecord]:
        if not self.runs_dir.is_dir():
            return []
        runs: list[VocabRunRecord] = []
        for path in self.runs_dir.glob("*/run.json"):
            try:
                rec = VocabRunRecord.model_validate_json(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            if domain and rec.domain != domain:
                continue
            runs.append(rec)
        runs.sort(key=lambda r: r.created_at, reverse=True)
        return runs[: max(1, limit)]

    def save_run_segments(self, run_id: str, segments: list[DocumentSegment]) -> None:
        run_dir = self.runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        lines = [seg.model_dump_json() for seg in segments]
        _atomic_write_text(run_dir / "segments.jsonl", "\n".join(lines) + ("\n" if lines else ""))

    def load_run_segments(self, run_id: str) -> list[DocumentSegment]:
        path = self.runs_dir / run_id / "segments.jsonl"
        if not path.is_file():
            return []
        out: list[DocumentSegment] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s:
                out.append(DocumentSegment.model_validate_json(s))
        return out

    def save_run_candidates(self, run_id: str, candidates: list[VocabCandidateRecord]) -> None:
        run_dir = self.runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        lines = [c.model_dump_json() for c in candidates]
        _atomic_write_text(
            run_dir / "candidates.jsonl", "\n".join(lines) + ("\n" if lines else "")
        )

    def load_run_candidates(self, run_id: str) -> list[VocabCandidateRecord]:
        path = self.runs_dir / run_id / "candidates.jsonl"
        if not path.is_file():
            return []
        out: list[VocabCandidateRecord] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s:
                out.append(VocabCandidateRecord.model_validate_json(s))
        return out

    def save_eval_run(self, eval_id: str, payload: dict[str, object]) -> None:
        self.ensure_schema()
        path = self.evals_dir / f"{eval_id}.json"
        _atomic_write_text(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")

    def list_eval_runs(self, *, domain: str | None = None) -> list[dict[str, object]]:
        if not self.evals_dir.is_dir():
            return []
        out: list[dict[str, object]] = []
        for path in sorted(self.evals_dir.glob("*.json"), reverse=True):
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if domain and raw.get("domain") != domain:
                    continue
                out.append(raw)
        return out


def get_vocab_store(root: Path | None = None) -> AbstractVocabStore:
    """Return the configured VocabStore (local file/JSONL mirror by default)."""
    return FileVocabStore(root=root)
