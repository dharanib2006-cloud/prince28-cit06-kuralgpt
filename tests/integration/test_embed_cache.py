import pytest
from sqlalchemy import func, select

from kuralgpt.db.chunks import ChunkRepository
from kuralgpt.db.session import get_session_factory
from kuralgpt.ingest.chunk import Piece
from kuralgpt.ingest.embed import FakeEmbedder, cache_counts, embed_chunks
from kuralgpt.models import Document, EmbeddingCache, Page

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def create_chunks():
    async with get_session_factory()() as session:
        await session.execute(EmbeddingCache.__table__.delete())

        document = Document(
            external_id="embedding-cache-test",
            title="Embedding Cache Integration Test",
            doc_type="pdf",
            sha256="b" * 64,
            metadata_={"source": "integration-test"},
        )
        document.pages.append(
            Page(
                page_no=1,
                text="First sample text for embedding. Second sample text for embedding.",
                headings=["Introduction"],
            )
        )
        session.add(document)
        await session.commit()
        await session.refresh(document)

        pieces = [
            Piece(
                ordinal=0,
                kind="parent",
                text="Parent content for embedding tests.",
                page_no=1,
                page_end=1,
                headings=["Introduction"],
            ),
            Piece(
                ordinal=1,
                kind="text",
                text="First sample text for embedding.",
                page_no=1,
                page_end=1,
                headings=["Introduction"],
                parent=0,
            ),
            Piece(
                ordinal=2,
                kind="text",
                text="Second sample text for embedding.",
                page_no=1,
                page_end=1,
                headings=["Introduction"],
                parent=0,
            ),
        ]

        repository = ChunkRepository(session)
        await repository.replace(document, "structure", pieces)

        return document.id


async def test_embed_chunks_saves_vectors(clean_database):
    await create_chunks()
    embedder = FakeEmbedder(dims=8)

    async with get_session_factory()() as session:
        result = await embed_chunks(session, embedder, "structure")

        saved = await session.scalar(
            select(func.count())
            .select_from(EmbeddingCache)
            .where(
                EmbeddingCache.model == embedder.model,
                EmbeddingCache.dims == embedder.dims,
            )
        )

        assert result["embedded"] == 2
        assert result["batches"] == 1
        assert saved == 2
        assert embedder.calls == 1


async def test_embed_chunks_does_not_embed_cached_text_again(clean_database):
    await create_chunks()
    embedder = FakeEmbedder(dims=8)

    async with get_session_factory()() as session:
        first = await embed_chunks(session, embedder, "structure")
        second = await embed_chunks(session, embedder, "structure")

        assert first["embedded"] == 2
        assert second["embedded"] == 0
        assert second["batches"] == 0
        assert embedder.calls == 1


async def test_cache_counts_reports_cached_and_missing_text(clean_database):
    await create_chunks()
    embedder = FakeEmbedder(dims=8)

    async with get_session_factory()() as session:
        before = await cache_counts(session, embedder, "structure")

        assert before == {
            "texts": 2,
            "cached": 0,
            "missing": 2,
        }

        await embed_chunks(session, embedder, "structure")

        after = await cache_counts(session, embedder, "structure")

        assert after == {
            "texts": 2,
            "cached": 2,
            "missing": 0,
        }
