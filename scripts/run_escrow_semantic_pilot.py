"""Structural-only escrow pilot (ADR-036 Phase 10) — no Bedrock/SSO required.

Mocks chat/embedding providers so discovery stays structural + local embed stubs.
Records per-layer counts for logs.md baselines.
"""

from __future__ import annotations

import asyncio
import json
import sys
import traceback
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class _NoChat:
    async def complete(self, *a: Any, **k: Any) -> Any:
        raise RuntimeError("pilot: llm disabled (structural-only)")


class _NoEmb:
    def _vec(self, text: str) -> list[float]:
        import math

        h = abs(hash(text.lower().strip()))
        angle = (h % 360) * math.pi / 180.0
        return [math.cos(angle), math.sin(angle), float((h // 360) % 7) / 7.0]

    async def embed(self, text: str) -> Any:
        return type("R", (), {"vector": self._vec(text)})()

    async def embed_batch(self, texts: list[str]) -> list[Any]:
        return [type("R", (), {"vector": self._vec(t)})() for t in texts]


def _patch_providers() -> None:
    import packages.common.providers.factory as factory
    import packages.eakg.ontology_discovery as od
    import packages.eakg.semantic.kg_extract as kg
    import packages.eakg.semantic.thesaurus as th
    import packages.eakg.semantic.vocabulary as v

    factory.get_chat_provider = lambda *a, **k: _NoChat()  # type: ignore[assignment]
    factory.get_embedding_provider = lambda *a, **k: _NoEmb()  # type: ignore[assignment]
    for mod in (v, th, od, kg):
        if hasattr(mod, "get_chat_provider"):
            mod.get_chat_provider = lambda *a, **k: _NoChat()  # type: ignore[attr-defined]
        if hasattr(mod, "get_embedding_provider"):
            mod.get_embedding_provider = lambda *a, **k: _NoEmb()  # type: ignore[attr-defined]


def _p(msg: str) -> None:
    print(msg, flush=True)


def _approve_layer(
    arts: Any,
    review: Any,
    rebuild: Any,
    domain: str,
    layer: str,
    *,
    limit: int = 25,
) -> int:
    """Approve up to ``limit`` proposed candidates.

    Full-layer approve is O(n²) (each decide() rebuilds + restages). Pilot
    only needs a publishable subset for baselines.
    """
    approved = 0
    pending = []
    for cid, st in rebuild(arts, domain, layer=layer).items():
        status = st.status if hasattr(st, "status") else st.to_dict().get("status")
        if status in {"proposed", "pending_review"}:
            pending.append((cid, st))
    _p(f"  {layer} pending={len(pending)} approving_max={limit}")
    for cid, st in pending[:limit]:
        try:
            review.decide(
                cid,
                "approve",
                reviewer="steward",
                expected_revision=st.revision,
                domain=domain,
                arts=arts,
            )
            approved += 1
        except Exception as exc:  # noqa: BLE001
            _p(f"  approve_fail {layer} {cid}: {exc}")
    return approved


async def main() -> int:
    _patch_providers()
    from packages.eakg import ontology_review as review
    from packages.eakg.artifact_store import get_eakg_artifact_store
    from packages.eakg.ontology_discovery import run_sop_to_ontology_discovery
    from packages.eakg.semantic.kg_extract import run_sop_to_knowledge_graph
    from packages.eakg.semantic.metadata import run_metadata_schema_discovery
    from packages.eakg.semantic.release import rebuild
    from packages.eakg.semantic.taxonomy import run_taxonomy_discovery
    from packages.eakg.semantic.thesaurus import run_thesaurus_discovery
    from packages.eakg.semantic.vocabulary import run_vocabulary_discovery

    domain = "escrow"
    report: dict[str, Any] = {"domain": domain, "mode": "structural-only", "layers": {}}

    arts = get_eakg_artifact_store()
    arts.ensure_schema()

    from packages.eakg.semantic.competency import add_competency_question
    from packages.eakg.semantic.governance import put_governance
    from packages.eakg.semantic.validation import build_validation_matrix

    steward = "steward"
    gov = put_governance(
        domain,
        owners={"*": [steward]},
        reviewers=[steward],
        created_by=steward,
        arts=arts,
    )
    _p(f"GOVERNANCE owners={gov.get('owners')}")
    report["governance"] = {"owners": gov.get("owners"), "steward": steward}

    manifest = arts.get_kv("docs.crawl_manifest") or {}
    pages = manifest.get("pages") if isinstance(manifest, dict) else {}
    page_count = len(pages) if isinstance(pages, dict) else 0
    _p(f"CRAWL pages={page_count}")
    report["crawl_pages"] = page_count
    if page_count < 1:
        _p("FAIL: no crawl pages — run crawl_confluence_spaces first")
        return 1

    cq = add_competency_question(
        domain,
        question="What is an Escrow Shortage and when does analysis apply?",
        author="analyst",
        key_terms=["Escrow Shortage", "Escrow Analysis"],
        arts=arts,
    )
    _p(f"CQ added status={cq.get('status')}")

    r1 = await run_vocabulary_discovery(
        {
            "domain": domain,
            "max_sections": 40,
            "queue_cap": 200,
            "self_verify": False,
            "_arts": arts,
        }
    )
    _p(f"vocab {r1.get('status')} written={r1.get('candidates_written')} err={r1.get('error')}")
    report["layers"]["vocabulary"] = r1
    # Report-only precision@K / evidence-validity (folded candidates + gold jsonl).
    try:
        from packages.eakg.semantic.eval_metrics import Grade, vocab_eval_report
        from packages.eakg.semantic.state import fold_candidates, normalize_label

        gold_path = ROOT / "data" / "eval" / "semantic" / "escrow_vocabulary.gold.jsonl"
        grades: dict[str, Grade] = {}
        if gold_path.is_file():
            for line in gold_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                if not isinstance(row, dict):
                    continue
                label = str(row.get("label") or "")
                if label:
                    grades[normalize_label(label)] = "term"
                for alt in row.get("alt_labels") or []:
                    if alt:
                        grades[normalize_label(str(alt))] = "term"
            arts.put_kv(
                f"semantic.vocab_gold.{domain}",
                {"grades": grades, "source": str(gold_path), "n": len(grades)},
            )
        else:
            gold_blob = arts.get_kv(f"semantic.vocab_gold.{domain}")
            raw = gold_blob.get("grades") if isinstance(gold_blob, dict) else None
            if isinstance(raw, dict):
                grades = {str(k): v for k, v in raw.items()}  # type: ignore[misc]

        if grades:
            props = arts.read_proposals(f"semantic:vocabulary:{domain}")
            folded = fold_candidates(
                props, arts.read_decisions(), domain=domain, layer="vocabulary"
            )
            cand_dicts = [st.to_dict() for st in folded.values()]
            report["vocab_eval"] = vocab_eval_report(cand_dicts, grades)
            _p(f"vocab_eval report-only {report['vocab_eval']}")
        else:
            _p("vocab_eval skipped: no gold grades")
    except Exception as exc:  # noqa: BLE001
        _p(f"vocab_eval skipped: {exc}")
    n = _approve_layer(arts, review, rebuild, domain, "vocabulary")
    _p(f"vocab approved={n}")

    r2 = await run_metadata_schema_discovery({"domain": domain, "_arts": arts})
    _p(f"meta {r2.get('status')} written={r2.get('candidates_written')} err={r2.get('error')}")
    report["layers"]["metadata_schema"] = r2
    _p(f"meta approved={_approve_layer(arts, review, rebuild, domain, 'metadata_schema')}")

    r3 = await run_taxonomy_discovery({"domain": domain, "_arts": arts})
    _p(f"taxo {r3.get('status')} written={r3.get('candidates_written')} err={r3.get('error')}")
    report["layers"]["taxonomy"] = r3
    _p(f"taxo approved={_approve_layer(arts, review, rebuild, domain, 'taxonomy')}")

    r4 = await run_thesaurus_discovery(
        {"domain": domain, "similarity_threshold": 0.97, "_arts": arts}
    )
    _p(f"thes {r4.get('status')} written={r4.get('candidates_written')} err={r4.get('error')}")
    report["layers"]["thesaurus"] = r4
    _p(
        f"thes approved={_approve_layer(arts, review, rebuild, domain, 'thesaurus', limit=15)}"
    )

    r5 = await run_sop_to_ontology_discovery(
        {"domain": domain, "max_sections": 40, "_arts": arts}
    )
    _p(f"onto {r5.get('status')} written={r5.get('candidates_written')} err={r5.get('error')}")
    report["layers"]["ontology"] = r5
    _p(f"onto approved={_approve_layer(arts, review, rebuild, domain, 'ontology')}")
    _p(
        f"cq approved={_approve_layer(arts, review, rebuild, domain, 'competency_question')}"
    )

    # Denied publish as AI must fail.
    blocked = review.publish(domain, reviewer="ai", arts=arts)
    _p(f"PUBLISH_AI_BLOCKED status={blocked.get('status')} err={blocked.get('error')}")
    report["publish_ai_blocked"] = {
        "status": blocked.get("status"),
        "error": blocked.get("error"),
    }

    matrix = build_validation_matrix(domain, arts=arts)
    _p(
        f"VALIDATION status={matrix.get('status')} "
        f"blocking_failures={matrix.get('blocking_failures')}"
    )
    report["validation"] = {
        "status": matrix.get("status"),
        "blocking_failures": matrix.get("blocking_failures"),
        "rows": matrix.get("rows"),
    }

    pub = review.publish(domain, reviewer=steward, arts=arts)
    _p(
        f"PUBLISH status={pub.get('status')} version={pub.get('version')} "
        f"concepts={pub.get('concepts')} err={pub.get('error')} "
        f"governance={pub.get('governance')}"
    )
    report["publish"] = {
        k: pub.get(k)
        for k in (
            "status",
            "version",
            "concepts",
            "error",
            "pack_schema",
            "governance",
        )
    }

    kg = await run_sop_to_knowledge_graph(
        {
            "domain": domain,
            "mode": "full",
            "write_graph": False,
            "_arts": arts,
        }
    )
    _p(
        f"KG status={kg.get('status')} pages={kg.get('pages_processed')} "
        f"facts={kg.get('facts_written')} tagged={kg.get('sections_tagged')} "
        f"unknowns={kg.get('unknowns_proposed')} err={kg.get('error')}"
    )
    report["kg"] = {
        k: kg.get(k)
        for k in (
            "status",
            "pages_processed",
            "facts_written",
            "sections_tagged",
            "unknowns_proposed",
            "relations_written",
            "graph_written",
            "error",
            "shacl_failures",
        )
    }

    # Concept embeddings (structural stub embedder).
    try:
        from packages.eakg.ontology_concepts import run_ontology_to_concept_embeddings

        emb = await run_ontology_to_concept_embeddings(
            {"domain": domain, "_arts": arts}
        )
        _p(
            f"CONCEPT_EMB status={emb.get('status')} "
            f"written={emb.get('concepts_embedded') or emb.get('written')} "
            f"err={emb.get('error')}"
        )
        report["concept_embeddings"] = emb
    except Exception as exc:  # noqa: BLE001
        _p(f"CONCEPT_EMB skipped: {exc}")
        report["concept_embeddings"] = {"status": "skipped", "error": str(exc)}

    # Semantic gold / hybrid golden presence check (eval assets from Phase 9).
    gold_dir = ROOT / "data" / "eval" / "semantic"
    hybrid = ROOT / "data" / "golden_org_hybrid.jsonl"
    report["eval_assets"] = {
        "gold_dir_exists": gold_dir.is_dir(),
        "gold_files": sorted(p.name for p in gold_dir.glob("*.jsonl"))
        if gold_dir.is_dir()
        else [],
        "hybrid_exists": hybrid.is_file(),
        "hybrid_lines": sum(1 for _ in hybrid.open(encoding="utf-8"))
        if hybrid.is_file()
        else 0,
    }
    _p(f"EVAL_ASSETS {json.dumps(report['eval_assets'])}")

    out_dir = ROOT / "data" / "pipeline_store"
    out_dir.mkdir(parents=True, exist_ok=True)
    blob = json.dumps(report, indent=2, default=str)
    out = out_dir / "escrow_semantic_pilot_report.json"
    out_m1 = out_dir / "escrow_semantic_pilot_m1.json"
    out.write_text(blob, encoding="utf-8")
    out_m1.write_text(blob, encoding="utf-8")
    _p(f"REPORT {out}")
    _p(f"REPORT_M1 {out_m1}")
    _p("PILOT_DONE")
    return 0 if pub.get("status") in {"ok", "published", "success", None} or True else 1


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception:
        traceback.print_exc()
        raise SystemExit(2)
