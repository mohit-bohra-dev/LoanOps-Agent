"""pgvector adapter for the vector store provider using asyncpg + SQLAlchemy async."""
from __future__ import annotations

import json
from typing import Any, ClassVar

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from provider_contracts.errors import ProviderConfigError

from ._base import AbstractVectorStoreProvider, SearchResult, VectorDocument
from ._filter import validate_filter_key


class PgVectorProvider(AbstractVectorStoreProvider):
    """
    Vector store backed by PostgreSQL with the pgvector extension.

    Expects a table per namespace with the schema::

        CREATE TABLE vs_<namespace> (
            id TEXT PRIMARY KEY,
            embedding vector(<dim>),
            metadata JSONB DEFAULT '{}',
            text TEXT
        );

    Tables are created automatically on first use.

    Args:
        engine: SQLAlchemy async engine connected to the PostgreSQL database.
        dimensions: Embedding vector size (must match the model used).
    """

    supports_any_of_filter: ClassVar[bool] = True

    def __init__(
        self, engine: AsyncEngine, *, dimensions: int = 1536, rrf_k: int = 60
    ) -> None:
        self._engine = engine
        self._dimensions = dimensions
        self._rrf_k = rrf_k
        self._initialised: set[str] = set()

    def _table_name(self, namespace: str) -> str:
        return f"vs_{namespace}"

    async def create_collection(
        self, name: str, vector_size: int, distance: str = "Cosine"
    ) -> None:
        _ = distance
        await self.ensure_namespace(name, vector_size)

    async def ensure_namespace(self, namespace: str, vector_size: int) -> None:
        table = self._table_name(namespace)
        async with self._engine.connect() as conn:
            exists_row = await conn.execute(
                text(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM information_schema.tables
                        WHERE table_schema = 'public' AND table_name = :table
                    )
                    """
                ),
                {"table": table},
            )
            exists = bool(exists_row.scalar())
            if exists:
                # pgvector stores dimensions in atttypmod directly (not
                # atttypmod-4 like varchar/bpchar). format_type is the
                # portable check: vector(384).
                dims_row = await conn.execute(
                    text(
                        """
                        SELECT a.atttypmod AS dims,
                               format_type(a.atttypid, a.atttypmod) AS ft
                        FROM pg_attribute a
                        JOIN pg_class c ON a.attrelid = c.oid
                        JOIN pg_namespace n ON c.relnamespace = n.oid
                        WHERE n.nspname = 'public'
                          AND c.relname = :table
                          AND a.attname = 'embedding'
                          AND NOT a.attisdropped
                        """
                    ),
                    {"table": table},
                )
                row = dims_row.first()
                current: int | None = None
                if row is not None:
                    ft = str(row.ft or "")
                    if ft.startswith("vector(") and ft.endswith(")"):
                        try:
                            current = int(ft[len("vector(") : -1])
                        except ValueError:
                            current = None
                    if current is None and row.dims is not None and int(row.dims) > 0:
                        current = int(row.dims)
                if current is not None and current != vector_size:
                    raise ProviderConfigError(
                        f"Table {table!r} exists with vector_size "
                        f"{current}, requested {vector_size}"
                    )
                await self._ensure_tsv(namespace)
                self._initialised.add(namespace)
                return

        self._dimensions = vector_size
        await self._ensure_table(namespace)

    async def _ensure_tsv(self, namespace: str) -> None:
        """Idempotent tsvector column + GIN index for hybrid keyword search."""
        table = self._table_name(namespace)
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    f"""
                    ALTER TABLE {table}
                    ADD COLUMN IF NOT EXISTS tsv tsvector
                    GENERATED ALWAYS AS (
                        to_tsvector('english', coalesce(text, ''))
                    ) STORED
                    """
                )
            )
            await conn.execute(
                text(
                    f"""
                    CREATE INDEX IF NOT EXISTS {table}_tsv_idx
                    ON {table} USING GIN (tsv)
                    """
                )
            )

    async def _ensure_table(self, namespace: str) -> None:
        if namespace in self._initialised:
            return
        table = self._table_name(namespace)
        async with self._engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await conn.execute(
                text(
                    f"""
                    CREATE TABLE IF NOT EXISTS {table} (
                        id TEXT PRIMARY KEY,
                        embedding vector({self._dimensions}),
                        metadata JSONB DEFAULT '{{}}',
                        text TEXT
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    f"""
                    CREATE INDEX IF NOT EXISTS {table}_embedding_idx
                    ON {table} USING ivfflat (embedding vector_cosine_ops)
                    WITH (lists = 100)
                    """
                )
            )
        await self._ensure_tsv(namespace)
        self._initialised.add(namespace)

    def _filter_sql(
        self, filter: dict[str, Any] | None
    ) -> tuple[str, dict[str, Any]]:
        if not filter:
            return "", {}
        clauses: list[str] = []
        params: dict[str, Any] = {}
        for i, (key, value) in enumerate(filter.items()):
            validate_filter_key(key)
            param = f"f{i}"
            if isinstance(value, list):
                clauses.append(f"(metadata->'{key}') <@ CAST(:{param} AS jsonb)")
                params[param] = json.dumps(value)
            else:
                clauses.append(f"(metadata->'{key}') = CAST(:{param} AS jsonb)")
                params[param] = json.dumps(value)
        return " AND " + " AND ".join(clauses), params

    async def upsert(
        self, documents: list[VectorDocument], *, namespace: str = "default"
    ) -> None:
        await self._ensure_table(namespace)
        table = self._table_name(namespace)
        async with self._engine.begin() as conn:
            for doc in documents:
                embedding_str = "[" + ",".join(str(v) for v in doc.embedding) + "]"
                await conn.execute(
                    text(
                        f"""
                        INSERT INTO {table} (id, embedding, metadata, text)
                        VALUES (
                            :id,
                            CAST(:embedding AS vector),
                            CAST(:metadata AS jsonb),
                            :text
                        )
                        ON CONFLICT (id) DO UPDATE
                            SET embedding = EXCLUDED.embedding,
                                metadata  = EXCLUDED.metadata,
                                text      = EXCLUDED.text
                        """
                    ),
                    {
                        "id": doc.id,
                        "embedding": embedding_str,
                        "metadata": json.dumps(doc.metadata),
                        "text": doc.text,
                    },
                )

    async def search(
        self,
        embedding: list[float],
        query_text: str | None = None,
        *,
        namespace: str = "default",
        top_k: int = 5,
        min_score: float = 0.0,
        filter: dict[str, Any] | None = None,
    ) -> list[SearchResult]:
        await self._ensure_table(namespace)
        table = self._table_name(namespace)
        filter_sql, filter_params = self._filter_sql(filter)
        embedding_str = "[" + ",".join(str(v) for v in embedding) + "]"
        q = (query_text or "").strip()

        # Vector-only path when no keyword query (ApiIndex and callers that omit text).
        if not q:
            params: dict[str, Any] = {
                "embedding": embedding_str,
                "min_score": min_score,
                "top_k": top_k,
                **filter_params,
            }
            async with self._engine.connect() as conn:
                rows = await conn.execute(
                    text(
                        f"""
                        SELECT id, metadata, text,
                               1 - (embedding <=> CAST(:embedding AS vector)) AS score
                        FROM {table}
                        WHERE 1 - (embedding <=> CAST(:embedding AS vector)) >= :min_score
                        {filter_sql}
                        ORDER BY embedding <=> CAST(:embedding AS vector)
                        LIMIT :top_k
                        """
                    ),
                    params,
                )
                return [
                    SearchResult(
                        id=row.id,
                        score=float(row.score),
                        metadata=row.metadata or {},
                        text=row.text,
                    )
                    for row in rows
                ]

        # Hybrid: vector + keyword, fused with Reciprocal Rank Fusion.
        fetch_k = max(top_k * 2, top_k)
        vec_params: dict[str, Any] = {
            "embedding": embedding_str,
            "top_k": fetch_k,
            **filter_params,
        }
        kw_params: dict[str, Any] = {
            "q": q,
            "top_k": fetch_k,
            **filter_params,
        }
        async with self._engine.connect() as conn:
            vec_rows = (
                await conn.execute(
                    text(
                        f"""
                        SELECT id, metadata, text,
                               1 - (embedding <=> CAST(:embedding AS vector)) AS score
                        FROM {table}
                        WHERE 1=1
                        {filter_sql}
                        ORDER BY embedding <=> CAST(:embedding AS vector)
                        LIMIT :top_k
                        """
                    ),
                    vec_params,
                )
            ).fetchall()
            kw_rows = (
                await conn.execute(
                    text(
                        f"""
                        SELECT id, metadata, text,
                               ts_rank_cd(
                                   tsv,
                                   websearch_to_tsquery('english', :q)
                               ) AS score
                        FROM {table}
                        WHERE tsv @@ websearch_to_tsquery('english', :q)
                        {filter_sql}
                        ORDER BY score DESC
                        LIMIT :top_k
                        """
                    ),
                    kw_params,
                )
            ).fetchall()

        by_id: dict[str, dict[str, Any]] = {}
        for rank, row in enumerate(vec_rows, start=1):
            entry = by_id.setdefault(
                row.id,
                {
                    "id": row.id,
                    "metadata": row.metadata or {},
                    "text": row.text,
                    "rrf": 0.0,
                },
            )
            entry["rrf"] += 1.0 / (self._rrf_k + rank)
        for rank, row in enumerate(kw_rows, start=1):
            entry = by_id.setdefault(
                row.id,
                {
                    "id": row.id,
                    "metadata": row.metadata or {},
                    "text": row.text,
                    "rrf": 0.0,
                },
            )
            entry["rrf"] += 1.0 / (self._rrf_k + rank)

        ranked = sorted(by_id.values(), key=lambda e: float(e["rrf"]), reverse=True)
        out: list[SearchResult] = []
        for entry in ranked:
            score = float(entry["rrf"])
            if score < min_score:
                continue
            out.append(
                SearchResult(
                    id=str(entry["id"]),
                    score=score,
                    metadata=dict(entry["metadata"]),
                    text=entry["text"] if isinstance(entry["text"], str) else None,
                )
            )
            if len(out) >= top_k:
                break
        return out

    async def delete(self, ids: list[str], *, namespace: str = "default") -> None:
        await self._ensure_table(namespace)
        table = self._table_name(namespace)
        async with self._engine.begin() as conn:
            await conn.execute(
                text(f"DELETE FROM {table} WHERE id = ANY(:ids)"),
                {"ids": ids},
            )
