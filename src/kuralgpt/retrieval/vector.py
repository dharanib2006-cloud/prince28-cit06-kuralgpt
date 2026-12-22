"""Vector search inside Postgres using pgvector."""

from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from kuralgpt.models import Chunk, Document

_VERSION: dict[str, tuple[int, ...]] = {}


@dataclass
class Hit:
    """Represent one matching chunk returned by vector search."""

    chunk_id: int
    document_id: int
    document: str
    url: str | None
    page_no: int
    page_end: int
    headings: list[str]
    kind: str
    text: str
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)
    parent_id: int | None = None
    ranks: dict[str, int] = field(default_factory=dict)

    @property
    def path(self) -> str:
        return str(self.metadata.get("path", ""))

    def row(self) -> dict[str, Any]:
        """Return the shape expected by retrieval evaluation."""
        return {
            **asdict(self),
            **self.metadata,
            "path": self.path,
        }

    def public(self, snippet: int = 300) -> dict[str, Any]:
        """Return a safe API representation containing a snippet."""
        body = " ".join(self.text.split())

        return {
            "chunk_id": self.chunk_id,
            "document": self.document,
            "url": self.url,
            "page": self.page_no,
            "headings": self.headings,
            "kind": self.kind,
            "score": round(self.score, 4),
            "snippet": body[:snippet] + ("…" if len(body) > snippet else ""),
            **({"ranks": self.ranks} if self.ranks else {}),
        }


def to_hit(
    chunk: Chunk,
    title: str,
    url: str | None,
    score: float,
) -> Hit:
    """Convert a database chunk into a search result."""
    return Hit(
        chunk_id=chunk.id,
        document_id=chunk.document_id,
        document=title,
        url=url,
        page_no=chunk.page_no,
        page_end=chunk.page_end,
        headings=list(chunk.headings or []),
        kind=chunk.kind,
        text=chunk.text,
        score=float(score),
        metadata=dict(chunk.metadata_ or {}),
        parent_id=chunk.parent_id,
    )


def with_filters(stmt, filters: dict[str, str] | None):
    """Apply metadata filters for scalar or list-valued metadata."""
    for key, value in (filters or {}).items():
        value = str(value).strip()
        if not value:
            continue

        stmt = stmt.where(
            or_(
                Chunk.metadata_[key].as_string() == value,
                Chunk.metadata_.contains({key: [value]}),
            )
        )

    return stmt


async def pgvector_version(session: AsyncSession) -> tuple[int, ...]:
    """Return the installed pgvector extension version."""
    if "v" not in _VERSION:
        found = await session.scalar(
            text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        )
        _VERSION["v"] = tuple(int(part) for part in (found or "0").split(".") if part.isdigit())

    return _VERSION["v"]


async def index_embeddings(
    session: AsyncSession,
    model: str,
    dims: int,
    strategy: str,
    document_id: int | None = None,
) -> int:
    """Copy cached embeddings onto matching chunks without calling a model."""
    sql = text(
        """
        UPDATE chunks AS c
        SET embedding = CAST(e.vector AS vector)
        FROM embedding_cache AS e
        WHERE e.sha256 = c.sha256
          AND e.model = :model
          AND e.dims = :dims
          AND c.strategy = :strategy
          AND c.kind <> 'parent'
          AND c.embedding IS NULL
          AND (
              CAST(:document_id AS integer) IS NULL
              OR c.document_id = :document_id
          )
        """
    )

    result = await session.execute(
        sql,
        {
            "model": model,
            "dims": dims,
            "strategy": strategy,
            "document_id": document_id,
        },
    )
    await session.commit()

    return int(result.rowcount or 0)


async def clear_embeddings(session: AsyncSession) -> int:
    """Clear all chunk embeddings."""
    result = await session.execute(text("UPDATE chunks SET embedding = NULL"))
    await session.commit()

    return int(result.rowcount or 0)


async def vector_search(
    session: AsyncSession,
    query: list[float],
    *,
    strategy: str,
    k: int = 5,
    filters: dict[str, str] | None = None,
    ef_search: int | None = None,
) -> list[Hit]:
    """Find the k chunks nearest to the supplied question embedding."""

    if ef_search:
        await session.execute(
            text("SELECT set_config('hnsw.ef_search', :value, true)"),
            {"value": str(int(ef_search))},
        )

    if filters and await pgvector_version(session) >= (0, 8):
        await session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))

    distance = Chunk.embedding.cosine_distance(query)

    stmt = (
        select(
            Chunk,
            Document.title,
            Document.source_url,
            distance.label("distance"),
        )
        .join(Document, Document.id == Chunk.document_id)
        .where(
            Chunk.embedding.is_not(None),
            Chunk.strategy == strategy,
            Chunk.kind != "parent",
        )
        .order_by(distance)
        .limit(k)
    )

    result = await session.execute(with_filters(stmt, filters))

    return [to_hit(chunk, title, url, 1 - dist) for chunk, title, url, dist in result]
