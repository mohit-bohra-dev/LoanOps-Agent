"""Batch-scoped read-only review aggregation across all knowledge families."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from packages.capability_kg.ontology import (
    CLASS_CROSS_APP_RELATIONSHIP,
    PRED_CONFIDENCE,
    PRED_DETECTOR_ID,
    PRED_FILE_PATH,
    PRED_FROM_APP,
    PRED_HAS_EVIDENCE,
    PRED_LINE_START,
    PRED_RELATIONSHIP_KIND,
    PRED_REPO_ID,
    PRED_REVIEW_STATUS,
    PRED_TO_APP,
    PRED_TO_AUTH,
    PRED_TO_DATASTORE,
    PRED_TO_OPERATION,
    PRED_TO_PACKAGE,
    PRED_TO_TOPIC,
    loanops_ns,
)
from packages.capability_kg.store import load_graph
from packages.common.providers.graph_store import AbstractGraphStore, named_graph_iri
from packages.common.settings import Settings, get_settings
from packages.eakg.artifact_store import AbstractEakgArtifactStore, content_hash_payload
from packages.eakg.ingest.batches import get_batch
from packages.eakg.past_experience import PAST_GRAPH_NAME, PAST_NS
from packages.eakg.pipeline_layout import postgres_dir, resolve_file_shard_dir
from packages.eakg.process_graph import PROCESS_NAMED_GRAPH_ID
from packages.eakg.semantic import release as sem_release
from rdflib.namespace import RDF

_RELATIONSHIP_SEMANTIC_KINDS = frozenset(
    {
        "relationship",
        "broader",
        "narrower",
        "related",
        "exact_match",
        "close_match",
        "exactMatch",
        "closeMatch",
        "subclass_of",
        "object_property",
    }
)

_SEMANTIC_PIPELINE_LAYERS: dict[str, str] = {
    "semantic_vocabulary": "vocabulary",
    "semantic_metadata_schema": "metadata_schema",
    "semantic_taxonomy": "taxonomy",
    "semantic_thesaurus": "thesaurus",
    "semantic_ontology": "ontology",
    "semantic_competency_questions": "competency_question",
    "sop_to_knowledge_graph": "ontology",
    "semantic_assist": "vocabulary",
}


def _binding_val(row: Mapping[str, Any], key: str) -> str | None:
    cell = row.get(key)
    if isinstance(cell, Mapping):
        val = cell.get("value")
        return str(val) if val is not None else None
    return None


def _batch_scope_context(batch: Mapping[str, Any]) -> dict[str, Any]:
    runs = [r for r in (batch.get("runs") or []) if isinstance(r, Mapping)]
    run_by_pipeline: dict[str, str] = {}
    repo_ids: list[str] = []
    issue_keys: list[str] = []
    for r in runs:
        pid = str(r.get("pipeline_id") or "")
        rid = str(r.get("run_id") or "")
        if pid and rid:
            run_by_pipeline[pid] = rid
        raw_rp = r.get("params")
        rparams: Mapping[str, Any] = raw_rp if isinstance(raw_rp, Mapping) else {}
        if rparams.get("repository_id"):
            repo_ids.append(str(rparams["repository_id"]))
        for x in rparams.get("repository_ids") or []:
            if str(x).strip():
                repo_ids.append(str(x).strip())
        for x in rparams.get("issue_keys") or []:
            if str(x).strip():
                issue_keys.append(str(x).strip())

    val_rep = batch.get("validation_report")
    if isinstance(val_rep, Mapping):
        raw_vp = val_rep.get("params")
        vparams: Mapping[str, Any] = raw_vp if isinstance(raw_vp, Mapping) else {}
        for x in vparams.get("repository_ids") or []:
            if str(x).strip():
                repo_ids.append(str(x).strip())
        for x in vparams.get("issue_keys") or []:
            if str(x).strip():
                issue_keys.append(str(x).strip())

    raw_bp = batch.get("params")
    bparams: Mapping[str, Any] = raw_bp if isinstance(raw_bp, Mapping) else {}
    if bparams.get("repository_id"):
        repo_ids.append(str(bparams["repository_id"]))
    for x in bparams.get("repository_ids") or []:
        if str(x).strip():
            repo_ids.append(str(x).strip())
    for x in bparams.get("issue_keys") or []:
        if str(x).strip():
            issue_keys.append(str(x).strip())

    return {
        "pipeline_ids": set(str(p) for p in (batch.get("pipeline_ids") or [])),
        "run_ids": {str(r) for r in (batch.get("run_ids") or []) if str(r).strip()},
        "run_by_pipeline": run_by_pipeline,
        "runs": runs,
        "repository_ids": list(dict.fromkeys(repo_ids)),
        "issue_keys": list(dict.fromkeys(issue_keys)),
        "domain": str(batch.get("domain") or "escrow"),
        "created_at": str(batch.get("created_at") or ""),
    }


def _collect_capability_proposals(
    arts: AbstractEakgArtifactStore,
    ctx: Mapping[str, Any],
) -> list[dict[str, Any]]:
    pipelines: set[str] = ctx["pipeline_ids"]
    if "capability_proposals" not in pipelines and not ctx["repository_ids"]:
        return []
    run_id = ctx["run_by_pipeline"].get("capability_proposals") or ctx["run_by_pipeline"].get(
        "code_to_engineering_kg"
    )
    repos = list(ctx["repository_ids"])
    if not repos and "capability_proposals" in pipelines:
        repos = [
            str(r.get("repository_id"))
            for r in arts.load_registry()
            if isinstance(r, Mapping) and r.get("repository_id")
        ]
    items: list[dict[str, Any]] = []
    for rid in repos:
        if rid.startswith("ontology:") or rid.startswith("semantic:"):
            continue
        for row in arts.read_proposals(rid):
            if not isinstance(row, dict):
                continue
            pid = str(row.get("proposal_id") or "")
            if not pid:
                continue
            raw_payload = row.get("payload")
            payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
            ev_refs = [str(e) for e in (row.get("evidence_refs") or []) if str(e).strip()]
            evidence = [{"evidence_ref": ref, "locator": ref} for ref in ev_refs]
            items.append(
                {
                    "item_id": pid,
                    "item_type": "entity",
                    "family": "capability",
                    "kind": str(row.get("kind") or "capability_label"),
                    "label": str(payload.get("label") or payload.get("action") or pid),
                    "status": str(row.get("status") or "pending_review"),
                    "confidence": row.get("confidence"),
                    "run_id": run_id,
                    "repository_id": str(row.get("repository_id") or rid),
                    "domain": ctx["domain"],
                    "layer": None,
                    "revision": None,
                    "content_hash": str(row.get("content_hash") or content_hash_payload(payload)),
                    "created_at": row.get("created_at"),
                    "evidence": evidence,
                    "evidence_refs": ev_refs,
                    "source_span": None,
                    "provenance": {"operation_key": payload.get("operation_key")},
                    "duplicate_suppressed": False,
                    "decide_target": "eakg_proposal",
                    "process_id": None,
                    "metadata": payload,
                }
            )
    return items


def _collect_engineering_items(
    arts: AbstractEakgArtifactStore,
    ctx: Mapping[str, Any],
) -> list[dict[str, Any]]:
    pipelines: set[str] = ctx["pipeline_ids"]
    if "code_to_engineering_kg" not in pipelines and "code_to_eakg" not in pipelines:
        return []
    run_id = ctx["run_by_pipeline"].get("code_to_engineering_kg") or ctx["run_by_pipeline"].get(
        "code_to_eakg"
    )
    items: list[dict[str, Any]] = []
    for rid in ctx["repository_ids"]:
        iface = arts.get_interface(rid)
        if not isinstance(iface, dict):
            continue
        for op in iface.get("operations") or []:
            if not isinstance(op, dict):
                continue
            op_key = str(op.get("key") or f"{rid}|{op.get('method')}|{op.get('path')}")
            ev_list = [e for e in (op.get("evidence") or []) if isinstance(e, dict)]
            ev_refs = [
                f"{e.get('repository_id', rid)}:{e.get('file_path', '')}:{e.get('line_start', 1)}"
                for e in ev_list
            ]
            if not ev_refs:
                ev_refs = [op_key]
            evidence = ev_list or [{"evidence_ref": op_key, "repository_id": rid}]
            items.append(
                {
                    "item_id": f"eng:op:{op_key}",
                    "item_type": "entity",
                    "family": "engineering",
                    "kind": "api_operation",
                    "label": f"{op.get('method', 'GET')} {op.get('path', '/')} ({op.get('action', '')})",
                    "status": "discovered",
                    "confidence": 1.0,
                    "run_id": run_id,
                    "repository_id": rid,
                    "domain": ctx["domain"],
                    "layer": None,
                    "revision": None,
                    "content_hash": content_hash_payload(
                        {
                            "method": op.get("method"),
                            "path": op.get("path"),
                            "action": op.get("action"),
                            "summary": op.get("summary"),
                        }
                    ),
                    "created_at": ctx["created_at"],
                    "evidence": evidence,
                    "evidence_refs": ev_refs,
                    "source_span": None,
                    "provenance": {"controller": op.get("controller"), "action": op.get("action")},
                    "duplicate_suppressed": False,
                    "decide_target": "none",
                    "process_id": None,
                    "metadata": {"operation_key": op_key, "method": op.get("method"), "path": op.get("path")},
                }
            )
    return items


async def _collect_relationships(
    ctx: Mapping[str, Any],
    *,
    graph_store: AbstractGraphStore | None,
    settings: Settings,
) -> list[dict[str, Any]]:
    pipelines: set[str] = ctx["pipeline_ids"]
    if "relationship_discovery" not in pipelines:
        return []
    run_id = ctx["run_by_pipeline"].get("relationship_discovery")
    ns_uri = settings.capability_kg.namespace
    repo_filter = {r.lower() for r in ctx["repository_ids"]}

    rows: list[dict[str, Any]] = []
    if graph_store is not None:
        graph_iri = named_graph_iri("cross_app", namespace=ns_uri)
        sparql = f"""
        PREFIX loanops: <{loanops_ns(ns_uri)}>
        SELECT ?rel ?kind ?fromApp ?toApp ?conf ?status ?det ?toOp ?toPkg ?toTopic ?toDs ?toAuth
               ?evRepo ?evFile ?evLine
        WHERE {{
          GRAPH <{graph_iri}> {{
            ?rel a loanops:{CLASS_CROSS_APP_RELATIONSHIP} ;
                 loanops:{PRED_RELATIONSHIP_KIND} ?kind ;
                 loanops:{PRED_FROM_APP} ?fromApp ;
                 loanops:{PRED_TO_APP} ?toApp ;
                 loanops:{PRED_CONFIDENCE} ?conf ;
                 loanops:{PRED_REVIEW_STATUS} ?status .
            OPTIONAL {{ ?rel loanops:{PRED_DETECTOR_ID} ?det . }}
            OPTIONAL {{ ?rel loanops:{PRED_TO_OPERATION} ?toOp . }}
            OPTIONAL {{ ?rel loanops:{PRED_TO_PACKAGE} ?toPkg . }}
            OPTIONAL {{ ?rel loanops:{PRED_TO_TOPIC} ?toTopic . }}
            OPTIONAL {{ ?rel loanops:{PRED_TO_DATASTORE} ?toDs . }}
            OPTIONAL {{ ?rel loanops:{PRED_TO_AUTH} ?toAuth . }}
            OPTIONAL {{
              ?rel loanops:{PRED_HAS_EVIDENCE} ?ev .
              OPTIONAL {{ ?ev loanops:{PRED_REPO_ID} ?evRepo . }}
              OPTIONAL {{ ?ev loanops:{PRED_FILE_PATH} ?evFile . }}
              OPTIONAL {{ ?ev loanops:{PRED_LINE_START} ?evLine . }}
            }}
          }}
        }}
        """
        try:
            raw = await graph_store.query(sparql)
            bindings = raw.get("results", {}).get("bindings", [])
        except Exception:  # noqa: BLE001
            bindings = []

        grouped: dict[str, dict[str, Any]] = {}
        for b in bindings:
            rel_uri = _binding_val(b, "rel")
            if not rel_uri:
                continue
            rel_id = rel_uri.rsplit("/", 1)[-1]
            from_app = (_binding_val(b, "fromApp") or "").rsplit("/", 1)[-1].removeprefix("app_")
            to_app = (_binding_val(b, "toApp") or "").rsplit("/", 1)[-1].removeprefix("app_")
            kind = _binding_val(b, "kind") or "relationship"
            conf_s = _binding_val(b, "conf")
            try:
                conf = float(conf_s) if conf_s is not None else None
            except ValueError:
                conf = None
            entry = grouped.setdefault(
                rel_id,
                {
                    "rel_id": rel_id,
                    "kind": kind,
                    "from_app": from_app,
                    "to_app": to_app,
                    "confidence": conf,
                    "status": _binding_val(b, "status") or "pending_review",
                    "detector_id": _binding_val(b, "det") or "",
                    "target_detail": (
                        _binding_val(b, "toOp")
                        or _binding_val(b, "toPkg")
                        or _binding_val(b, "toTopic")
                        or _binding_val(b, "toDs")
                        or _binding_val(b, "toAuth")
                        or ""
                    ),
                    "evidence": [],
                    "evidence_refs": [],
                },
            )
            ev_repo = _binding_val(b, "evRepo") or from_app
            ev_file = _binding_val(b, "evFile") or ""
            ev_line = _binding_val(b, "evLine") or "1"
            if ev_file:
                ref = f"{ev_repo}:{ev_file}:{ev_line}"
                if ref not in entry["evidence_refs"]:
                    entry["evidence_refs"].append(ref)
                    entry["evidence"].append(
                        {
                            "repository_id": ev_repo,
                            "file_path": ev_file,
                            "line_start": int(ev_line) if ev_line.isdigit() else 1,
                            "detector_id": entry["detector_id"],
                            "evidence_ref": ref,
                        }
                    )
        rows = list(grouped.values())

    if not rows:
        shard_root = resolve_file_shard_dir(settings.eakg_store.file_shard_dir)
        ttl_path = postgres_dir(shard_root) / "enterprise" / "cross_app.ttl"
        if ttl_path.is_file():
            g = load_graph(ttl_path, namespace=ns_uri)
            ns = loanops_ns(ns_uri)
            for s, _, _ in g.triples((None, RDF.type, ns[CLASS_CROSS_APP_RELATIONSHIP])):
                rel_id = str(s).rsplit("/", 1)[-1]
                kind = str(next(g.objects(s, ns[PRED_RELATIONSHIP_KIND]), "relationship"))
                from_app = str(next(g.objects(s, ns[PRED_FROM_APP]), "")).rsplit("/", 1)[-1].removeprefix("app_")
                to_app = str(next(g.objects(s, ns[PRED_TO_APP]), "")).rsplit("/", 1)[-1].removeprefix("app_")
                status = str(next(g.objects(s, ns[PRED_REVIEW_STATUS]), "pending_review"))
                conf_val = next(g.objects(s, ns[PRED_CONFIDENCE]), None)
                conf = float(str(conf_val)) if conf_val is not None else None
                ev_list: list[dict[str, Any]] = []
                ev_refs: list[str] = []
                for _, _, ev in g.triples((s, ns[PRED_HAS_EVIDENCE], None)):
                    er = str(next(g.objects(ev, ns[PRED_REPO_ID]), from_app))
                    ef = str(next(g.objects(ev, ns[PRED_FILE_PATH]), ""))
                    el = str(next(g.objects(ev, ns[PRED_LINE_START]), "1"))
                    if ef:
                        ref = f"{er}:{ef}:{el}"
                        ev_refs.append(ref)
                        ev_list.append({"repository_id": er, "file_path": ef, "line_start": int(el) if el.isdigit() else 1, "evidence_ref": ref})
                rows.append(
                    {
                        "rel_id": rel_id,
                        "kind": kind,
                        "from_app": from_app,
                        "to_app": to_app,
                        "confidence": conf,
                        "status": status,
                        "detector_id": str(next(g.objects(s, ns[PRED_DETECTOR_ID]), "")),
                        "target_detail": "",
                        "evidence": ev_list,
                        "evidence_refs": ev_refs,
                    }
                )

    items: list[dict[str, Any]] = []
    for r in rows:
        if repo_filter:
            ev_repos = {str(e.get("repository_id") or "").lower() for e in r["evidence"]}
            if (
                r["from_app"].lower() not in repo_filter
                and r["to_app"].lower() not in repo_filter
                and not (ev_repos & repo_filter)
            ):
                continue
        items.append(
            {
                "item_id": r["rel_id"],
                "item_type": "relationship",
                "family": "relationship",
                "kind": r["kind"],
                "label": f"{r['from_app']} --[{r['kind']}]--> {r['to_app']}",
                "status": r["status"],
                "confidence": r["confidence"],
                "run_id": run_id,
                "repository_id": r["from_app"],
                "domain": ctx["domain"],
                "layer": None,
                "revision": None,
                "content_hash": content_hash_payload(
                    {"id": r["rel_id"], "kind": r["kind"], "from": r["from_app"], "to": r["to_app"], "detail": r["target_detail"]}
                ),
                "created_at": ctx["created_at"],
                "evidence": r["evidence"],
                "evidence_refs": r["evidence_refs"],
                "source_span": None,
                "provenance": {"detector_id": r["detector_id"]},
                "duplicate_suppressed": False,
                "decide_target": "none",
                "process_id": None,
                "metadata": {
                    "from_application": r["from_app"],
                    "to_application": r["to_app"],
                    "target_detail": r["target_detail"],
                },
            }
        )
    return items


async def _collect_process_items(
    arts: AbstractEakgArtifactStore,
    ctx: Mapping[str, Any],
    *,
    graph_store: AbstractGraphStore | None,
    settings: Settings,
) -> list[dict[str, Any]]:
    pipelines: set[str] = ctx["pipeline_ids"]
    if "process_extraction" not in pipelines:
        return []
    run_id = ctx["run_by_pipeline"].get("process_extraction")
    domain = str(ctx["domain"])

    proposal = arts.get_kv(f"process_kg.proposal.{domain}")
    if not isinstance(proposal, dict):
        for r in ctx["runs"]:
            if r.get("pipeline_id") == "process_extraction":
                rep = r.get("report")
                if isinstance(rep, Mapping) and rep.get("proposal_path"):
                    pp = Path(str(rep["proposal_path"]))
                    if pp.is_file():
                        proposal = json.loads(pp.read_text(encoding="utf-8"))
                        break
    if not isinstance(proposal, dict):
        return []

    live_statuses: dict[str, str] = {}
    if graph_store is not None:
        ns_uri = settings.capability_kg.namespace
        graph_iri = named_graph_iri(PROCESS_NAMED_GRAPH_ID, namespace=ns_uri)
        q = f"""
        PREFIX loanops: <{loanops_ns(ns_uri)}>
        SELECT ?proc ?status WHERE {{
          GRAPH <{graph_iri}> {{
            ?proc loanops:{PRED_REVIEW_STATUS} ?status .
          }}
        }}
        """
        try:
            raw = await graph_store.query(q)
            for b in raw.get("results", {}).get("bindings", []):
                uri = _binding_val(b, "proc") or ""
                st = _binding_val(b, "status") or ""
                if uri and st:
                    local = uri.rsplit("/", 1)[-1].removeprefix("proc_")
                    live_statuses[local] = st
        except Exception:  # noqa: BLE001
            pass

    items: list[dict[str, Any]] = []
    for proc in proposal.get("processes") or []:
        if not isinstance(proc, dict):
            continue
        proc_id = str(proc.get("process_id") or "")
        page_id = str(proc.get("page_id") or "")
        page_url = str(proc.get("page_url") or "")
        proc_status = live_statuses.get(proc_id) or str(proposal.get("review_status") or "pending_review")

        for step in proc.get("steps") or []:
            if not isinstance(step, dict):
                continue
            sid = str(step.get("id") or "")
            sec = str(step.get("source_section") or "")
            ord_val = step.get("source_ordinal")
            locator = f"confluence:{page_id}#{sec}:{ord_val}"
            items.append(
                {
                    "item_id": f"proc:{proc_id}:step:{sid}",
                    "item_type": "entity",
                    "family": "process",
                    "kind": f"process_step:{step.get('kind') or 'task'}",
                    "label": str(step.get("label") or sid),
                    "status": proc_status,
                    "confidence": None,
                    "run_id": run_id,
                    "repository_id": None,
                    "domain": domain,
                    "layer": None,
                    "revision": None,
                    "content_hash": content_hash_payload(step),
                    "created_at": ctx["created_at"],
                    "evidence": [
                        {
                            "page_id": page_id,
                            "page_url": page_url,
                            "section": sec,
                            "ordinal": ord_val,
                            "locator": locator,
                        }
                    ],
                    "evidence_refs": [locator],
                    "source_span": None,
                    "provenance": {
                        "process_id": proc_id,
                        "page_id": page_id,
                        "page_url": page_url,
                        "section": sec,
                        "ordinal": ord_val,
                    },
                    "duplicate_suppressed": False,
                    "decide_target": "process",
                    "process_id": proc_id,
                    "metadata": {
                        "step_id": sid,
                        "systems": step.get("systems") or [],
                        "capability_keys": step.get("capability_keys") or [],
                    },
                }
            )

        for tr in proc.get("transitions") or []:
            if not isinstance(tr, dict):
                continue
            tid = str(tr.get("id") or "")
            sec = str(tr.get("source_section") or "")
            ord_val = tr.get("source_ordinal")
            locator = f"confluence:{page_id}#{sec}:{ord_val}"
            items.append(
                {
                    "item_id": f"proc:{proc_id}:tr:{tid}",
                    "item_type": "relationship",
                    "family": "process",
                    "kind": f"process_transition:{tr.get('kind') or 'normal'}",
                    "label": f"{tr.get('from_step')} -> {tr.get('to_step') or 'end'} ({tr.get('guard_label')})",
                    "status": proc_status,
                    "confidence": None,
                    "run_id": run_id,
                    "repository_id": None,
                    "domain": domain,
                    "layer": None,
                    "revision": None,
                    "content_hash": content_hash_payload(tr),
                    "created_at": ctx["created_at"],
                    "evidence": [
                        {
                            "page_id": page_id,
                            "page_url": page_url,
                            "section": sec,
                            "ordinal": ord_val,
                            "locator": locator,
                        }
                    ],
                    "evidence_refs": [locator],
                    "source_span": None,
                    "provenance": {
                        "process_id": proc_id,
                        "page_id": page_id,
                        "page_url": page_url,
                        "section": sec,
                        "ordinal": ord_val,
                    },
                    "duplicate_suppressed": False,
                    "decide_target": "process",
                    "process_id": proc_id,
                    "metadata": {
                        "transition_id": tid,
                        "from_step": tr.get("from_step"),
                        "to_step": tr.get("to_step"),
                        "guard_label": tr.get("guard_label"),
                    },
                }
            )
    return items


async def _collect_past_experience(
    ctx: Mapping[str, Any],
    *,
    graph_store: AbstractGraphStore | None,
) -> list[dict[str, Any]]:
    pipelines: set[str] = ctx["pipeline_ids"]
    if "past_experience_ingest" not in pipelines or graph_store is None:
        return []
    run_id = ctx["run_by_pipeline"].get("past_experience_ingest")
    graph_iri = named_graph_iri(PAST_GRAPH_NAME)
    sparql = f"""
    PREFIX past: <{PAST_NS}>
    SELECT ?issueKey ?rcSummary ?rcCategory ?rcRef ?rcSpan ?rcReview
           ?lesson ?preventionRule ?learnRef ?learnSpan ?learnReview
    WHERE {{
      GRAPH <{graph_iri}> {{
        ?issue a past:Issue ;
               past:issueKey ?issueKey ;
               past:causedBy ?rc .
        ?rc past:summary ?rcSummary ;
            past:category ?rcCategory ;
            past:sourceRef ?rcRef ;
            past:sourceSpan ?rcSpan ;
            past:reviewState ?rcReview .
        OPTIONAL {{
          ?learn past:derivedFrom ?rc ;
                 past:lesson ?lesson ;
                 past:preventionRule ?preventionRule ;
                 past:sourceRef ?learnRef ;
                 past:sourceSpan ?learnSpan ;
                 past:reviewState ?learnReview .
        }}
      }}
    }}
    """
    try:
        raw = await graph_store.query(sparql)
        bindings = raw.get("results", {}).get("bindings", [])
    except Exception:  # noqa: BLE001
        return []

    key_filter = {k.upper() for k in ctx["issue_keys"]}
    seen_ids: set[str] = set()
    items: list[dict[str, Any]] = []

    for row in bindings:
        ikey = _binding_val(row, "issueKey")
        if not ikey:
            continue
        if key_filter and ikey.upper() not in key_filter:
            continue

        rc_summary = _binding_val(row, "rcSummary")
        rc_ref = _binding_val(row, "rcRef") or f"jira:{ikey}"
        rc_span = _binding_val(row, "rcSpan") or ""
        rc_review = _binding_val(row, "rcReview") or "auto"
        rc_id = f"past:rc:{ikey}"
        if rc_summary and rc_id not in seen_ids:
            seen_ids.add(rc_id)
            items.append(
                {
                    "item_id": rc_id,
                    "item_type": "entity",
                    "family": "past_experience",
                    "kind": "root_cause",
                    "label": f"[{ikey}] {rc_summary}",
                    "status": rc_review,
                    "confidence": None,
                    "run_id": run_id,
                    "repository_id": None,
                    "domain": ctx["domain"],
                    "layer": None,
                    "revision": None,
                    "content_hash": content_hash_payload({"ikey": ikey, "summary": rc_summary, "span": rc_span}),
                    "created_at": ctx["created_at"],
                    "evidence": [{"source_ref": rc_ref, "source_span": rc_span, "quote": rc_span}],
                    "evidence_refs": [rc_ref],
                    "source_span": rc_span,
                    "provenance": {"issue_key": ikey, "source_ref": rc_ref},
                    "duplicate_suppressed": False,
                    "decide_target": "none",
                    "process_id": None,
                    "metadata": {
                        "issue_key": ikey,
                        "category": _binding_val(row, "rcCategory") or "unknown",
                    },
                }
            )

        lesson = _binding_val(row, "lesson")
        learn_ref = _binding_val(row, "learnRef") or rc_ref
        learn_span = _binding_val(row, "learnSpan") or ""
        learn_review = _binding_val(row, "learnReview") or "auto"
        learn_id = f"past:learning:{ikey}"
        if lesson and learn_id not in seen_ids:
            seen_ids.add(learn_id)
            items.append(
                {
                    "item_id": learn_id,
                    "item_type": "entity",
                    "family": "past_experience",
                    "kind": "learning",
                    "label": f"[{ikey}] {lesson}",
                    "status": learn_review,
                    "confidence": None,
                    "run_id": run_id,
                    "repository_id": None,
                    "domain": ctx["domain"],
                    "layer": None,
                    "revision": None,
                    "content_hash": content_hash_payload({"ikey": ikey, "lesson": lesson, "span": learn_span}),
                    "created_at": ctx["created_at"],
                    "evidence": [{"source_ref": learn_ref, "source_span": learn_span, "quote": learn_span}],
                    "evidence_refs": [learn_ref],
                    "source_span": learn_span,
                    "provenance": {"issue_key": ikey, "source_ref": learn_ref},
                    "duplicate_suppressed": False,
                    "decide_target": "none",
                    "process_id": None,
                    "metadata": {
                        "issue_key": ikey,
                        "prevention_rule": _binding_val(row, "preventionRule") or "",
                    },
                }
            )
    return items


def _collect_semantic_items(
    arts: AbstractEakgArtifactStore,
    ctx: Mapping[str, Any],
) -> list[dict[str, Any]]:
    pipelines: set[str] = ctx["pipeline_ids"]
    sem_pipelines = [p for p in pipelines if p in _SEMANTIC_PIPELINE_LAYERS]
    if not sem_pipelines:
        return []

    domain = str(ctx["domain"])
    layers = list(dict.fromkeys(_SEMANTIC_PIPELINE_LAYERS[p] for p in sem_pipelines))
    batch_run_ids: set[str] = ctx["run_ids"]
    fallback_run_id = ctx["run_by_pipeline"].get(sem_pipelines[0])

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for layer in layers:
        states = sem_release.rebuild(arts, domain, layer=layer)
        for cand in states.values():
            if cand.candidate_id in seen:
                continue
            ext = cand.extraction if isinstance(cand.extraction, dict) else {}
            cand_run = str(ext.get("run_id") or ext.get("pipeline_run_id") or "").strip()
            if batch_run_ids and cand_run and cand_run not in batch_run_ids:
                continue
            seen.add(cand.candidate_id)
            run_tag = cand_run if cand_run in batch_run_ids else fallback_run_id
            ev_list = [dict(e) for e in (cand.evidence or []) if isinstance(e, dict)]
            ev_refs = [
                f"sop:{e.get('page_id', e.get('source_id', ''))}#{e.get('section_key', '')}"
                for e in ev_list
                if e.get("page_id") or e.get("source_id")
            ]
            item_type = (
                "relationship" if cand.kind in _RELATIONSHIP_SEMANTIC_KINDS else "entity"
            )
            items.append(
                {
                    "item_id": cand.candidate_id,
                    "item_type": item_type,
                    "family": "semantic",
                    "kind": cand.kind,
                    "label": cand.pref_label or cand.label,
                    "status": cand.status,
                    "confidence": cand.confidence,
                    "run_id": run_tag,
                    "repository_id": None,
                    "domain": domain,
                    "layer": cand.layer,
                    "revision": cand.revision,
                    "content_hash": content_hash_payload(
                        {
                            "label": cand.pref_label or cand.label,
                            "definition": cand.definition,
                            "definitions": cand.definitions,
                            "relation": cand.relation,
                            "revision": cand.revision,
                        }
                    ),
                    "created_at": cand.created_at,
                    "evidence": ev_list,
                    "evidence_refs": ev_refs,
                    "source_span": str(ev_list[0].get("quote") or "") if ev_list else None,
                    "provenance": ev_list[0].get("locator") if ev_list else None,
                    "duplicate_suppressed": bool(
                        cand.duplicate_of_suggestions or cand.status == "merged"
                    ),
                    "decide_target": "semantic_candidate",
                    "process_id": None,
                    "metadata": {
                        "signature": cand.signature,
                        "layer": cand.layer,
                        "revision": cand.revision,
                        "relation": cand.relation,
                    },
                }
            )
    return items


async def list_batch_review(
    arts: AbstractEakgArtifactStore,
    batch_id: str,
    *,
    graph_store: AbstractGraphStore | None = None,
    settings: Settings | None = None,
    family: str | None = None,
) -> list[dict[str, Any]]:
    """Aggregate read-only review items with evidence and run tags for one batch."""
    batch = get_batch(arts, batch_id)
    if batch is None:
        raise KeyError(f"unknown batch: {batch_id}")

    cfg = settings or get_settings()
    ctx = _batch_scope_context(batch)

    items: list[dict[str, Any]] = []
    items.extend(_collect_capability_proposals(arts, ctx))
    items.extend(_collect_engineering_items(arts, ctx))
    items.extend(await _collect_relationships(ctx, graph_store=graph_store, settings=cfg))
    items.extend(
        await _collect_process_items(arts, ctx, graph_store=graph_store, settings=cfg)
    )
    items.extend(await _collect_past_experience(ctx, graph_store=graph_store))
    items.extend(_collect_semantic_items(arts, ctx))

    if family:
        items = [it for it in items if it.get("family") == family]

    return items
