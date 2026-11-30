import pytest
from sqlalchemy import func, select

from kuralgpt.db.chunks import ChunkRepository
from kuralgpt.db.session import get_session_factory
from kuralgpt.ingest.chunk import Piece
from kuralgpt.models import Chunk, Document, Page

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def create_document():
    async with get_session_factory()() as session:
        document = Document(
            external_id="chunk-store-test",
            title="Chunk Store Integration Test",
            doc_type="pdf",
            sha256="a" * 64,
            metadata_={"source": "integration-test", "theme": ["education"]},
        )
        document.pages.append(
            Page(
                page_no=1,
                text="This is sample content for testing chunk storage.",
                headings=["Introduction"],
            )
        )
        session.add(document)
        await session.commit()
        await session.refresh(document)
        return document.id


def make_pieces():
    return [
        Piece(
            ordinal=0,
            kind="parent",
            text="Parent content for the document.",
            page_no=1,
            page_end=1,
            headings=["Introduction"],
        ),
        Piece(
            ordinal=1,
            kind="text",
            text="Child content for the document.",
            page_no=1,
            page_end=1,
            headings=["Introduction"],
            parent=0,
        ),
    ]


async def test_replace_stores_chunks_and_parent_relationship(clean_database):
    document_id = await create_document()

    async with get_session_factory()() as session:
        document = await session.get(Document, document_id)
        repository = ChunkRepository(session)

        count = await repository.replace(document, "structure", make_pieces())

        assert count == 1

    async with get_session_factory()() as session:
        chunks = list(
            await session.scalars(
                select(Chunk).where(Chunk.document_id == document_id).order_by(Chunk.ordinal)
            )
        )

        assert len(chunks) == 2
        assert chunks[0].kind == "parent"
        assert chunks[1].kind == "text"
        assert chunks[1].parent_id == chunks[0].id
        assert chunks[1].metadata_["theme"] == ["education"]


async def test_replace_does_not_create_duplicate_chunks(clean_database):
    document_id = await create_document()

    async with get_session_factory()() as session:
        document = await session.get(Document, document_id)
        repository = ChunkRepository(session)

        await repository.replace(document, "structure", make_pieces())
        await repository.replace(document, "structure", make_pieces())

        count = await session.scalar(
            select(func.count())
            .select_from(Chunk)
            .where(
                Chunk.document_id == document_id,
                Chunk.strategy == "structure",
            )
        )

        assert count == 2


async def test_exists_checks_document_and_strategy(clean_database):
    document_id = await create_document()

    async with get_session_factory()() as session:
        document = await session.get(Document, document_id)
        repository = ChunkRepository(session)

        assert await repository.exists(document_id, "structure") is False

        await repository.replace(document, "structure", make_pieces())

        assert await repository.exists(document_id, "structure") is True
        assert await repository.exists(document_id, "fixed") is False


async def test_refresh_metadata_updates_existing_chunks(clean_database):
    document_id = await create_document()

    async with get_session_factory()() as session:
        document = await session.get(Document, document_id)
        repository = ChunkRepository(session)

        await repository.replace(document, "structure", make_pieces())

        document.metadata_ = {
            "source": "integration-test",
            "theme": ["education", "ethics"],
            "kural_no": ["1"],
        }
        await session.commit()

        await repository.refresh_metadata(document)

    async with get_session_factory()() as session:
        chunks = list(await session.scalars(select(Chunk).where(Chunk.document_id == document_id)))

        assert len(chunks) == 2
        for chunk in chunks:
            assert chunk.metadata_["theme"] == ["education", "ethics"]
            assert chunk.metadata_["kural_no"] == ["1"]
