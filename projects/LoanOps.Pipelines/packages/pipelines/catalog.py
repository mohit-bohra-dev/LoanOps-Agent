"""Declarative pipeline catalog (ADR-033)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from packages.api_index.catalog import load_operations, mismatch_report
from packages.api_index.refresh import refresh_all, refresh_app
from packages.common.providers.factory import (
    get_chat_provider,
    get_embedding_provider,
    get_graph_store,
    get_issue_tracker_provider,
    get_scm_provider,
)
from packages.common.settings import get_settings
from packages.eakg.runtime import eakg_runtime


@dataclass(frozen=True)
class PipelineSpec:
    """One catalog entry: metadata + async entrypoint(params) -> report dict."""

    pipeline_id: str
    title: str
    description: str
    entrypoint: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
    default_params: dict[str, Any] = field(default_factory=dict)
    downstream: tuple[str, ...] = ()
    long_running: bool = False
    # Informational only (catalog listing). Layer runners already fail-fast
    # when required approved pack layers are missing — never auto-cascaded.
    requires_approved_layers: tuple[str, ...] = ()


async def _run_openapi_to_api_index(params: dict[str, Any]) -> dict[str, Any]:
    environment = str(params.get("environment") or "dev")
    sidecar_only = bool(params.get("sidecar_only") or False)
    repository_id = params.get("repository_id")
    if repository_id:
        report = await refresh_app(
            repository_id=str(repository_id),
            environment=environment,
            sidecar_only=sidecar_only,
        )
    else:
        report = await refresh_all(environment=environment, sidecar_only=sidecar_only)

    # Quality: mismatch_report against written OperationSet.
    quality_status = "skipped"
    quality: dict[str, Any] = {}
    try:
        cfg = get_settings()
        _registry, store, _arts = eakg_runtime(cfg)
        op_set = load_operations(store.root, environment)
        if op_set is not None:
            quality = mismatch_report(op_set)
            ambiguous = quality.get("ambiguous") or []
            unbound = quality.get("capabilities_unbound") or []
            quality_status = "warning" if ambiguous or unbound else "passed"
    except Exception as exc:  # noqa: BLE001
        quality = {"error": str(exc)[:200]}
        quality_status = "skipped"

    report = dict(report)
    report["quality_status"] = quality_status
    report["quality"] = {
        "openapi_only_count": len(quality.get("openapi_only") or []),
        "eakg_only_count": len(quality.get("eakg_only") or []),
        "ambiguous_count": len(quality.get("ambiguous") or []),
        "capabilities_unbound_count": len(quality.get("capabilities_unbound") or []),
        **(
            {"error": quality["error"]}
            if "error" in quality
            else {}
        ),
    }

    # Persist asset hashes for freshness badges.
    try:
        from packages.pipelines.freshness import (
            hashes_from_operations_file,
            store_api_index_hashes,
        )

        hashes = hashes_from_operations_file(environment)
        if hashes is not None:
            _r, _s, arts = eakg_runtime()
            store_api_index_hashes(arts, environment, hashes)
    except Exception:  # noqa: BLE001
        pass

    return report


async def _run_eakg_sync_nightly(params: dict[str, Any]) -> dict[str, Any]:
    from packages.eakg.sync import sync_nightly

    _ = params
    report = await sync_nightly()
    return {"status": "ok", **{k: v for k, v in report.items()}}


async def _run_code_to_eakg(params: dict[str, Any]) -> dict[str, Any]:
    from packages.eakg.sync import sync_repo

    repository_id = str(params.get("repository_id") or "").strip()
    if not repository_id:
        return {"status": "failed", "error": "repository_id required"}
    report = await sync_repo(repository_id)
    return {"status": "ok", "repository_id": repository_id, **report}


async def _run_capability_embeddings(params: dict[str, Any]) -> dict[str, Any]:
    from packages.eakg.embed import embed_from_settings

    _ = params
    embedder = get_embedding_provider()

    async def _embed(text: str) -> list[float]:
        emb = await embedder.embed(text)
        return list(emb.vector)

    path = await embed_from_settings(_embed)
    return {"status": "ok", "path": str(path)}


async def _run_crawl(params: dict[str, Any]) -> dict[str, Any]:
    from packages.docs.crawl_pipeline import run_crawl_confluence_spaces

    return await run_crawl_confluence_spaces(params)


async def _run_link_graph(params: dict[str, Any]) -> dict[str, Any]:
    from packages.docs.link_pipeline import run_sop_to_link_graph

    return await run_sop_to_link_graph(params)


async def _run_sop_to_doc_embeddings(params: dict[str, Any]) -> dict[str, Any]:
    from packages.docs.ingest import run_sop_to_doc_embeddings

    return await run_sop_to_doc_embeddings(params)


async def _run_sop_to_graphrag(params: dict[str, Any]) -> dict[str, Any]:
    from packages.graph_rag.build import build_and_index

    cfg = get_settings()
    doc_links = Path(str(params.get("doc_links") or "data/docs/doc_links.json"))
    corpus = Path(str(params.get("corpus") or cfg.data.confluence.artifact_dir or "data/sops/_confluence"))
    artifact_dir = Path(str(params.get("artifact_dir") or "data/graphrag"))
    extract = bool(params.get("extract") or False)
    rebuild = bool(params.get("rebuild") or False)
    n = await build_and_index(
        doc_links_path=doc_links,
        corpus_root=corpus,
        artifact_dir=artifact_dir,
        extract=extract,
        write_repo_artifact=True,
        rebuild=rebuild,
    )
    return {"status": "ok", "communities": n}


async def _run_semantic_vocabulary(params: dict[str, Any]) -> dict[str, Any]:
    from packages.vocab.discovery import run_vocabulary_discovery

    return await run_vocabulary_discovery(params)


async def _run_semantic_structured_index(params: dict[str, Any]) -> dict[str, Any]:
    from packages.eakg.artifact_store import get_eakg_artifact_store
    from packages.vocab.structured_index_build import build_structured_index

    arts = params.get("_arts") or get_eakg_artifact_store()
    arts.ensure_schema()
    return build_structured_index({**params, "_arts": arts})


async def _run_semantic_metadata_schema(params: dict[str, Any]) -> dict[str, Any]:
    from packages.eakg.semantic.metadata import run_metadata_schema_discovery

    return await run_metadata_schema_discovery(params)


async def _run_semantic_taxonomy(params: dict[str, Any]) -> dict[str, Any]:
    from packages.eakg.semantic.taxonomy import run_taxonomy_discovery

    return await run_taxonomy_discovery(params)


async def _run_semantic_thesaurus(params: dict[str, Any]) -> dict[str, Any]:
    from packages.eakg.semantic.thesaurus import run_thesaurus_discovery

    return await run_thesaurus_discovery(params)


async def _run_semantic_ontology(params: dict[str, Any]) -> dict[str, Any]:
    from packages.eakg.ontology_discovery import run_sop_to_ontology_discovery

    report = await run_sop_to_ontology_discovery(params)
    return {**report, "layer": "ontology"}


async def _run_semantic_competency_questions(params: dict[str, Any]) -> dict[str, Any]:
    from packages.eakg.semantic.competency import suggest_competency_questions

    return await suggest_competency_questions(params)


async def _run_sop_to_knowledge_graph(params: dict[str, Any]) -> dict[str, Any]:
    from packages.eakg.semantic.kg_extract import run_sop_to_knowledge_graph

    return await run_sop_to_knowledge_graph(params)


async def _run_semantic_assist(params: dict[str, Any]) -> dict[str, Any]:
    from packages.eakg.semantic.assist import run_semantic_assist

    return await run_semantic_assist(params)


async def _run_ontology_to_concept_embeddings(params: dict[str, Any]) -> dict[str, Any]:
    from packages.eakg.ontology_concepts import run_ontology_to_concept_embeddings

    return await run_ontology_to_concept_embeddings(params)


async def _run_code_to_engineering_kg(params: dict[str, Any]) -> dict[str, Any]:
    """Re-onboard one repo with engineering_graph=True (Graphify AST + links)."""
    from packages.eakg.onboard import onboard_repository
    from packages.eakg.runtime import eakg_runtime as rt

    repository_id = str(params.get("repository_id") or "").strip()
    if not repository_id:
        return {"status": "failed", "error": "repository_id required"}
    cfg = get_settings()
    registry, store, _arts = rt(cfg)
    rec = registry.get(repository_id)
    if rec is None:
        return {"status": "failed", "error": f"unknown repository: {repository_id}"}
    local = Path(cfg.eakg.workspace_dir) / repository_id
    report = await onboard_repository(
        registry,
        store,
        rec,
        settings=cfg,
        local_path=local if local.is_dir() else None,
        run_semantic=False,
        engineering_graph=True,
    )
    return {"status": "ok", "repository_id": repository_id, **report}


def _parse_str_list(raw: object) -> list[str] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        return [s.strip() for s in raw.split(",") if s.strip()]
    if isinstance(raw, (list, tuple, set)):
        return [str(s).strip() for s in raw if str(s).strip()]
    return None


async def _run_past_experience_ingest(params: dict[str, Any]) -> dict[str, Any]:
    """Ingest Jira issues and GitLab MRs into GraphStore past-experience graph."""
    from packages.eakg.past_experience import ingest_past_experience

    raw_keys = params.get("issue_keys")
    issue_keys: list[str] | None = None
    if raw_keys is not None:
        parsed = _parse_str_list(raw_keys)
        if parsed is None:
            return {"status": "failed", "error": "issue_keys must be a list of issue keys"}
        issue_keys = parsed

    include_open = bool(params.get("include_open") or False)
    include_unlinked_mrs = bool(params.get("include_unlinked_mrs") or False)

    issue_tracker = get_issue_tracker_provider()
    scm = get_scm_provider()
    graph_store = get_graph_store()
    from packages.common.providers.factory import get_pii_provider
    from packages.common.settings import get_settings

    cfg = get_settings()
    pii_provider: Any | None = None
    try:
        pii_provider = get_pii_provider()
    except Exception:  # noqa: BLE001 — non-fatal fallback if PII provider unconfigured
        logger.warning("PII provider unavailable during past_experience_ingest")

    counts = await ingest_past_experience(
        issue_tracker,
        scm,
        graph_store,
        include_open=include_open,
        include_unlinked_mrs=include_unlinked_mrs,
        issue_keys=issue_keys,
        jira_project_to_gitlab=cfg.past_experience.jira_project_to_gitlab,
        max_http_calls=cfg.past_experience.max_http_calls_per_discovery,
        pii_provider=pii_provider,
    )
    return {
        "status": "ok",
        "issue_keys": issue_keys,
        "include_open": include_open,
        "include_unlinked_mrs": include_unlinked_mrs,
        **counts,
    }


async def _run_capability_proposals(params: dict[str, Any]) -> dict[str, Any]:
    """Generate pending_review capability proposals for registered repositories."""
    from packages.eakg.capability_proposals import propose_for_repo

    raw_ids = params.get("repository_ids")
    if raw_ids is None and params.get("repository_id"):
        raw_ids = [params["repository_id"]]
    rids = _parse_str_list(raw_ids)
    if not rids:
        return {"status": "failed", "error": "repository_ids required"}

    cfg = get_settings()
    registry, store, _arts = eakg_runtime(cfg)
    unknown = [rid for rid in rids if registry.get(rid) is None]
    if unknown:
        return {
            "status": "failed",
            "error": f"unknown repository_ids: {', '.join(unknown)}",
        }

    ifaces = {rid: store.read_interface(rid) for rid in rids}
    missing = [rid for rid, iface in ifaces.items() if iface is None]
    if missing:
        return {
            "status": "failed",
            "error": f"missing interface for repository_ids: {', '.join(missing)}",
        }

    use_llm = bool(params.get("use_llm") or False)
    chat_complete = None
    if use_llm:
        chat = get_chat_provider()

        async def _complete(prompt: str) -> str:
            resp = await chat.complete(prompt, temperature=0.0, json_mode=True)
            return resp.content

        chat_complete = _complete

    by_repository: dict[str, int] = {}
    total = 0
    for rid in rids:
        iface = ifaces[rid]
        assert iface is not None
        props = await propose_for_repo(
            iface,
            store,
            use_llm=use_llm,
            chat_complete=chat_complete,
        )
        by_repository[rid] = len(props)
        total += len(props)

    return {
        "status": "ok",
        "repository_ids": rids,
        "proposals_created": total,
        "by_repository": by_repository,
    }


async def _run_relationship_discovery(params: dict[str, Any]) -> dict[str, Any]:
    """Rebuild cross-app relationships as pending_review edges only."""
    from packages.eakg.onboard import rebuild_cross_app

    raw_ids = params.get("repository_ids")
    if raw_ids is None and params.get("repository_id"):
        raw_ids = [params["repository_id"]]
    rids: list[str] | None = None
    if raw_ids is not None:
        rids = _parse_str_list(raw_ids)
        if not rids:
            return {
                "status": "failed",
                "error": "repository_ids must not be empty when provided",
            }

    cfg = get_settings()
    registry, store, _arts = eakg_runtime(cfg)
    if rids is not None:
        unknown = [rid for rid in rids if registry.get(rid) is None]
        if unknown:
            return {
                "status": "failed",
                "error": f"unknown repository_ids: {', '.join(unknown)}",
            }

    gs = get_graph_store()
    result = await rebuild_cross_app(
        registry,
        store,
        settings=cfg,
        force=bool(params.get("force", True)),
        graph_store=gs,
        repository_ids=rids,
        pending_review_only=True,
    )
    return {
        "status": "ok",
        "repository_ids": rids,
        "review_status": "pending_review",
        **result,
    }


def _default_process_fixture_dir() -> Path:
    for candidate in (
        Path("data/process_kg/fixtures"),
        Path("projects/LoanOps.Eakg/packages/eakg/tests/fixtures/process"),
    ):
        if candidate.is_dir():
            return candidate
    return Path("projects/LoanOps.Eakg/packages/eakg/tests/fixtures/process")


async def _run_process_extraction(params: dict[str, Any]) -> dict[str, Any]:
    """Extract process drafts, write proposal artifact, and load pending_review graph."""
    import json

    from packages.eakg.process_extract import ProcessDraft, extract_page, load_maps
    from packages.eakg.process_graph import (
        default_fixture_names,
        extract_bundle,
        load_processes,
        maps_dir_default,
        report_extraction,
        write_proposal,
    )
    from packages.eakg.process_validate import ValidationResult, validate_process

    domain = str(params.get("domain") or "escrow").strip() or "escrow"
    write_graph = bool(params.get("write_graph", True))
    maps_dir = Path(str(params.get("maps_dir") or maps_dir_default()))
    if not maps_dir.is_dir():
        return {"status": "failed", "error": f"process maps directory not found: {maps_dir}"}

    fixture_dir = Path(str(params.get("fixture_dir") or _default_process_fixture_dir()))
    cfg = get_settings()
    _reg, store, arts = eakg_runtime(cfg)
    arts.ensure_schema()

    raw_names = params.get("names")
    raw_page_ids = params.get("page_ids")

    drafts: list[ProcessDraft] = []
    validations: dict[str, ValidationResult] = {}

    if raw_names is not None:
        names = _parse_str_list(raw_names)
        if not names:
            return {"status": "failed", "error": "names must not be empty when provided"}
        missing_files = [
            name
            for name in names
            if not (
                (fixture_dir / f"{name}.md").is_file()
                and (fixture_dir / f"{name}.meta.json").is_file()
            )
        ]
        if missing_files:
            return {
                "status": "failed",
                "error": f"unknown process fixture names: {', '.join(missing_files)}",
            }
        drafts, validations = extract_bundle(fixture_dir, maps_dir, names)
    elif raw_page_ids is not None:
        page_ids = _parse_str_list(raw_page_ids)
        if not page_ids:
            return {"status": "failed", "error": "page_ids must not be empty when provided"}
        manifest = arts.get_kv("docs.crawl_manifest") or {}
        pages_map = manifest.get("pages") if isinstance(manifest.get("pages"), dict) else {}

        fixture_by_pid: dict[str, tuple[Path, Path]] = {}
        if fixture_dir.is_dir():
            for meta_file in sorted(fixture_dir.glob("*.meta.json")):
                try:
                    meta_obj = json.loads(meta_file.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    continue
                pid_val = str(meta_obj.get("page_id") or "").strip()
                md_file = meta_file.with_name(
                    meta_file.name.removesuffix(".meta.json") + ".md"
                )
                if pid_val and md_file.is_file():
                    fixture_by_pid[pid_val] = (md_file, meta_file)

        resolved_inputs: list[tuple[str, dict[str, Any]]] = []
        missing_pids: list[str] = []
        for pid in page_ids:
            entry = pages_map.get(pid) if isinstance(pages_map, dict) else None
            if isinstance(entry, dict) and entry.get("path"):
                body = arts.get_sop_page(str(entry["path"]))
                if body is not None:
                    meta_dict: dict[str, Any] = {
                        "page_id": pid,
                        "title": str(entry.get("title") or pid),
                        "version": int(str(entry.get("version") or "0") or 0),
                        "url": str(entry.get("source_url") or ""),
                    }
                    resolved_inputs.append((body, meta_dict))
                    continue
            if pid in fixture_by_pid:
                md_f, meta_f = fixture_by_pid[pid]
                resolved_inputs.append(
                    (
                        md_f.read_text(encoding="utf-8"),
                        json.loads(meta_f.read_text(encoding="utf-8")),
                    )
                )
                continue
            missing_pids.append(pid)

        if missing_pids:
            return {
                "status": "failed",
                "error": f"unresolvable page_ids: {', '.join(missing_pids)}",
            }

        maps = load_maps(maps_dir)
        for md_text, meta_obj in resolved_inputs:
            draft = extract_page(md_text, meta_obj, maps)
            drafts.append(draft)
            validations[draft.process_id] = validate_process(draft)
    else:
        default_names = default_fixture_names()
        missing_files = [
            name
            for name in default_names
            if not (
                (fixture_dir / f"{name}.md").is_file()
                and (fixture_dir / f"{name}.meta.json").is_file()
            )
        ]
        if missing_files:
            return {
                "status": "failed",
                "error": f"process fixtures unavailable: {', '.join(missing_files)}",
            }
        drafts, validations = extract_bundle(fixture_dir, maps_dir, default_names)

    proposal_path = Path(
        str(params.get("proposal_path") or (store.root / "process_kg" / f"{domain}.proposal.json"))
    )
    write_proposal(proposal_path, drafts, validations)
    proposal_payload = json.loads(proposal_path.read_text(encoding="utf-8"))
    arts.put_kv(f"process_kg.proposal.{domain}", proposal_payload)

    graph_load: dict[str, Any] | None = None
    if write_graph:
        gs = get_graph_store()
        graph_load = await load_processes(
            gs,
            drafts,
            validations,
            namespace=cfg.capability_kg.namespace,
        )

    return {
        "status": "ok",
        "domain": domain,
        "proposal_path": str(proposal_path),
        "process_count": len(drafts),
        "processes": [d.process_id for d in drafts],
        "report": report_extraction(drafts, validations),
        **({"graph_load": graph_load} if graph_load is not None else {}),
    }


PIPELINES: dict[str, PipelineSpec] = {
    "openapi_to_api_index": PipelineSpec(
        pipeline_id="openapi_to_api_index",
        title="OpenAPI + EAKG → ApiIndex Vectors",
        description=(
            "Fetches OpenAPI specs per app, joins with EAKG interfaces, "
            "and embeds callable operations into the vector store."
        ),
        entrypoint=_run_openapi_to_api_index,
        default_params={
            "environment": "dev",
            "repository_id": None,
            "sidecar_only": False,
        },
    ),
    "eakg_sync_nightly": PipelineSpec(
        pipeline_id="eakg_sync_nightly",
        title="EAKG nightly sync",
        description="Spec refresh, onboard changed repos, cross-app rebuild, publish catalog.",
        entrypoint=_run_eakg_sync_nightly,
        default_params={},
        downstream=("openapi_to_api_index", "eakg_to_capability_embeddings"),
        long_running=True,
    ),
    "code_to_eakg": PipelineSpec(
        pipeline_id="code_to_eakg",
        title="Code → EAKG (one repo)",
        description=(
            "Clone/extract one registered repository into EAKG. Long-running "
            "(git + Roslyn/regex)."
        ),
        entrypoint=_run_code_to_eakg,
        default_params={"repository_id": None},
        long_running=True,
    ),
    "eakg_to_capability_embeddings": PipelineSpec(
        pipeline_id="eakg_to_capability_embeddings",
        title="EAKG → capability embeddings",
        description="Embed capability text from GraphDB/shards into the embeddings store.",
        entrypoint=_run_capability_embeddings,
        default_params={},
    ),
    "crawl_confluence_spaces": PipelineSpec(
        pipeline_id="crawl_confluence_spaces",
        title="Crawl Confluence spaces",
        description=(
            "Crawls Confluence by space_keys and/or page_ids / ancestor_ids "
            "(params override settings; single-page via page_ids). Writes SOP "
            "page cache + crawl manifest + raw section links. Scoped page_ids "
            "merges into the existing manifest."
        ),
        entrypoint=_run_crawl,
        default_params={"dry_run": False, "cascade_downstream": False},
        downstream=("sop_to_link_graph", "sop_to_doc_embeddings"),
        long_running=True,
    ),
    "sop_to_link_graph": PipelineSpec(
        pipeline_id="sop_to_link_graph",
        title="SOP → link graph",
        description=(
            "Rebuilds the cross-page doc link graph from crawl-captured hyperlinks "
            "(falls back to a deterministic markdown-link corpus scan)."
        ),
        entrypoint=_run_link_graph,
        default_params={},
    ),
    "sop_to_doc_embeddings": PipelineSpec(
        pipeline_id="sop_to_doc_embeddings",
        title="SOP → doc embeddings",
        description=(
            "Incrementally embeds crawled SOP/Confluence pages into the docs vector "
            "namespace, re-embedding only changed pages and deleting removed ones. "
            "Falls back to a full ingest when no crawl manifest exists yet."
        ),
        entrypoint=_run_sop_to_doc_embeddings,
        default_params={},
    ),
    "sop_to_graphrag": PipelineSpec(
        pipeline_id="sop_to_graphrag",
        title="SOP → GraphRAG",
        description="Build document communities and index summary vectors.",
        entrypoint=_run_sop_to_graphrag,
        default_params={
            "doc_links": "data/docs/doc_links.json",
            "extract": False,
            "rebuild": False,
        },
    ),
    "semantic_vocabulary": PipelineSpec(
        pipeline_id="semantic_vocabulary",
        title="Semantic vocabulary discovery",
        description=(
            "ADR-036 Stage 1: controlled vocabulary from crawled SOPs. Writes "
            "proposed candidates only; never mutates approved packs."
        ),
        entrypoint=_run_semantic_vocabulary,
        default_params={
            "domain": "escrow",
            "space_keys": None,
            "max_sections": 50,
            "similarity_threshold": 0.82,
            "dry_run": False,
            "force": False,
            "queue_cap": 200,
            "scoring_version": "termhood-v1",
            "prompt_version": "candidate-term-extraction-v4",
            "few_shot_k": 4,
            "self_verify": True,
            "emit_nesting_hints": True,
            "enable_structured": False,
            "rebuild_structured_index": False,
            "classify_duplicates": False,
            "save_extraction_run": True,
            "repository_ids": None,
            "domain_source_rule": None,
            "allow_unmatched_structured": False,
        },
        long_running=True,
    ),
    "semantic_structured_index": PipelineSpec(
        pipeline_id="semantic_structured_index",
        title="Build structured vocabulary index",
        description=(
            "Populate semantic.structured_index.{domain} from EAKG RepoInterface "
            "and OpenAPI artifacts for corroboration (hiddenLabel + evidence)."
        ),
        entrypoint=_run_semantic_structured_index,
        default_params={
            "domain": "escrow",
            "environment": "dev",
            "repository_ids": None,
            "domain_source_rule": None,
            "dry_run": False,
        },
        long_running=False,
    ),
    "semantic_metadata_schema": PipelineSpec(
        pipeline_id="semantic_metadata_schema",
        title="Semantic metadata schema discovery",
        description=(
            "ADR-036 Stage 2: SOP / section metadata fields from crawl. Writes "
            "proposed candidates only."
        ),
        entrypoint=_run_semantic_metadata_schema,
        default_params={
            "domain": "escrow",
            "dry_run": False,
        },
        long_running=True,
    ),
    "semantic_taxonomy": PipelineSpec(
        pipeline_id="semantic_taxonomy",
        title="Semantic taxonomy discovery",
        description=(
            "ADR-036 Stage 3: broader/narrower from heading hierarchy over "
            "approved vocabulary. Writes proposed candidates only."
        ),
        entrypoint=_run_semantic_taxonomy,
        default_params={
            "domain": "escrow",
            "dry_run": False,
        },
        requires_approved_layers=("vocabulary",),
        long_running=True,
    ),
    "semantic_thesaurus": PipelineSpec(
        pipeline_id="semantic_thesaurus",
        title="Semantic thesaurus discovery",
        description=(
            "ADR-036 Stage 4: related / closeMatch from embeddings + link graph "
            "over approved vocabulary. Writes proposed candidates only; no auto-merge."
        ),
        entrypoint=_run_semantic_thesaurus,
        default_params={
            "domain": "escrow",
            "similarity_threshold": 0.88,
            "max_close_matches_per_term": 5,
            "dry_run": False,
        },
        requires_approved_layers=("vocabulary",),
        long_running=True,
    ),
    "semantic_ontology": PipelineSpec(
        pipeline_id="semantic_ontology",
        title="Semantic ontology discovery",
        description=(
            "ADR-036 Stage 5: classes / properties (structural + grounded LLM). "
            "Writes proposed ontology candidates only; no embedding auto-merge."
        ),
        entrypoint=_run_semantic_ontology,
        default_params={
            "domain": "escrow",
            "space_keys": None,
            "max_sections": 50,
            "sample_ratio": 1.0,
            "similarity_threshold": 0.82,
            "dry_run": False,
            "force": False,
        },
        requires_approved_layers=("vocabulary",),
        long_running=True,
    ),
    "semantic_competency_questions": PipelineSpec(
        pipeline_id="semantic_competency_questions",
        title="Semantic competency question suggest",
        description=(
            "ADR-036 amendment: grounded LLM suggest for competency_question "
            "candidates. Writes proposed only; never decides or publishes."
        ),
        entrypoint=_run_semantic_competency_questions,
        default_params={
            "domain": "escrow",
            "max_sections": 20,
            "dry_run": False,
        },
        long_running=True,
    ),
    "semantic_assist": PipelineSpec(
        pipeline_id="semantic_assist",
        title="AI-assisted semantic gap analysis",
        description=(
            "ADR-036 amendment: structural + grounded LLM gap analysis. Writes "
            "proposed vocabulary/taxonomy candidates and findings only — never "
            "approves or publishes."
        ),
        entrypoint=_run_semantic_assist,
        default_params={
            "domain": "escrow",
            "max_sections": 15,
            "dry_run": False,
        },
        long_running=True,
    ),
    "sop_to_knowledge_graph": PipelineSpec(
        pipeline_id="sop_to_knowledge_graph",
        title="SOP → knowledge graph",
        description=(
            "ADR-036 Stage 6: ontology-guided extraction with provenance, "
            "unknowns routed to vocabulary review, per-page GraphDB named graphs, "
            "and docs.section_concepts join. mode=full|mentions."
        ),
        entrypoint=_run_sop_to_knowledge_graph,
        default_params={
            "domain": "escrow",
            "mode": "full",
            "write_graph": True,
            "force": False,
        },
        downstream=("ontology_to_concept_embeddings",),
        requires_approved_layers=("ontology",),
        long_running=True,
    ),
    "ontology_to_concept_embeddings": PipelineSpec(
        pipeline_id="ontology_to_concept_embeddings",
        title="Ontology → concept embeddings",
        description=(
            "Manual ADR-035 Phase 3: embeds label+definition+synonyms for every "
            "approved concept across one or more domains into the "
            "'ontology_concepts' vector namespace. Query-time hint source only; "
            "never a citation source. Never cascades from crawl."
        ),
        entrypoint=_run_ontology_to_concept_embeddings,
        default_params={
            "domain": None,
            "domains": None,
        },
    ),
    "code_to_engineering_kg": PipelineSpec(
        pipeline_id="code_to_engineering_kg",
        title="Code → Engineering KG",
        description=(
            "Onboard one repo with Graphify engineering graph + operation links. "
            "Long-running."
        ),
        entrypoint=_run_code_to_engineering_kg,
        default_params={"repository_id": None},
        long_running=True,
    ),
    "past_experience_ingest": PipelineSpec(
        pipeline_id="past_experience_ingest",
        title="Past Experience → GraphStore",
        description=(
            "Ingest Jira issues and GitLab merge requests with verified "
            "RootCause/Learning spans into the GraphStore past-experience graph."
        ),
        entrypoint=_run_past_experience_ingest,
        default_params={
            "issue_keys": None,
            "include_open": False,
            "include_unlinked_mrs": False,
        },
        long_running=True,
    ),
    "capability_proposals": PipelineSpec(
        pipeline_id="capability_proposals",
        title="Capability proposals",
        description=(
            "Generate pending_review capability label/intent proposals from "
            "extracted repository interfaces."
        ),
        entrypoint=_run_capability_proposals,
        default_params={
            "repository_ids": None,
            "use_llm": False,
        },
        long_running=True,
    ),
    "relationship_discovery": PipelineSpec(
        pipeline_id="relationship_discovery",
        title="Cross-app relationship discovery",
        description=(
            "Rebuild cross-application relationship edges from extracted "
            "interfaces and TAAC bindings (pending_review only)."
        ),
        entrypoint=_run_relationship_discovery,
        default_params={
            "repository_ids": None,
            "force": True,
        },
        long_running=True,
    ),
    "process_extraction": PipelineSpec(
        pipeline_id="process_extraction",
        title="SOP → Process KG",
        description=(
            "Extract business process steps, transitions, and capability links "
            "from SOP pages and load into GraphStore as pending_review."
        ),
        entrypoint=_run_process_extraction,
        default_params={
            "page_ids": None,
            "names": None,
            "domain": "escrow",
            "write_graph": True,
        },
        long_running=True,
    ),
}


def get_pipeline(pipeline_id: str) -> PipelineSpec | None:
    return PIPELINES.get(pipeline_id)
