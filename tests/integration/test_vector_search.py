"""Integration tests for pgvector indexing and search."""

import pytest
from sqlalchemy import select

from kuralgpt.db.session import get_session_factory
from kuralgpt.models import Chunk, Document, EmbeddingCache
from kuralgpt.retrieval.vector import (
    clear_embeddings,
    index_embeddings,
    vector_search,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")

DIMS = 768
MODEL = "vector-search-test-model"


def make_vector(index: int) -> list[float]:
    """Create a deterministic unit vector."""
    vector = [0.0] * DIMS
    vector[index] = 1.0
    return vector


async def create_search_data(session):
    """Create one document with two searchable chunks."""
    document = Document(
        external_id="vector-search-integration-test",
        title="Vector Search Integration Test",
        doc_type="pdf",
        sha256="a" * 64,
        metadata_={"source": "integration-test"},
    )
    session.add(document)
    await session.flush()

    first = Chunk(
        document_id=document.id,
        strategy="structure",
        ordinal=0,
        kind="text",
        page_no=1,
        page_end=1,
        headings=["Kindness"],
        metadata_={"topic": "kindness"},
        tokens=10,
        sha256="1" * 64,
        text="Kindness makes a person valuable.",
        embedding=make_vector(0),
    )

    second = Chunk(
        document_id=document.id,
        strategy="structure",
        ordinal=1,
        kind="text",
        page_no=2,
        page_end=2,
        headings=["Courage"],
        metadata_={"topic": "courage"},
        tokens=10,
        sha256="2" * 64,
        text="Courage helps people face difficulties.",
        embedding=make_vector(1),
    )

    session.add_all([first, second])
    await session.commit()
    return document.id


async def test_index_embeddings_copies_cached_vectors(clean_database):
    async with get_session_factory()() as session:
        document = Document(
            external_id="vector-index-integration-test",
            title="Vector Index Test",
            doc_type="pdf",
            sha256="b" * 64,
            metadata_={},
        )
        session.add(document)
        await session.flush()

        chunk = Chunk(
            document_id=document.id,
            strategy="structure",
            ordinal=0,
            kind="text",
            page_no=1,
            page_end=1,
            headings=[],
            metadata_={},
            tokens=5,
            sha256="3" * 64,
            text="A cached vector test.",
        )
        session.add(chunk)
        session.add(
            EmbeddingCache(
                sha256="3" * 64,
                model=MODEL,
                dims=DIMS,
                vector=make_vector(0),
            )
        )
        await session.commit()

        indexed = await index_embeddings(
            session,
            MODEL,
            DIMS,
            "structure",
            document.id,
        )

        saved_chunk = await session.scalar(select(Chunk).where(Chunk.id == chunk.id))

        assert indexed == 1
        assert saved_chunk.embedding is not None
        assert len(saved_chunk.embedding) == DIMS


async def test_vector_search_returns_nearest_chunk_first(clean_database):
    async with get_session_factory()() as session:
        await create_search_data(session)

        hits = await vector_search(
            session,
            make_vector(0),
            strategy="structure",
            k=2,
        )

        assert len(hits) == 2
        assert hits[0].text == "Kindness makes a person valuable."
        assert hits[0].score > hits[1].score


async def test_vector_search_applies_metadata_filters(clean_database):
    async with get_session_factory()() as session:
        await create_search_data(session)

        hits = await vector_search(
            session,
            make_vector(0),
            strategy="structure",
            k=5,
            filters={"topic": "courage"},
        )

        assert len(hits) == 1
        assert hits[0].text == "Courage helps people face difficulties."
        assert hits[0].metadata["topic"] == "courage"


async def test_clear_embeddings_removes_vectors_from_search(clean_database):
    async with get_session_factory()() as session:
        await create_search_data(session)

        cleared = await clear_embeddings(session)

        hits = await vector_search(
            session,
            make_vector(0),
            strategy="structure",
            k=5,
        )

        assert cleared == 2
        assert hits == []
