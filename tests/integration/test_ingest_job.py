"""Integration tests for ingestion jobs and items."""

import uuid

import pytest
from sqlalchemy import select

from kuralgpt.db.ingest_jobs import create_job, get_job, update_item
from kuralgpt.db.session import get_session_factory
from kuralgpt.models import IngestItem

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_create_job_with_multiple_items(clean_database):
    """Create a job and verify its queued items are stored."""
    session_factory = get_session_factory()
    job_id = uuid.uuid4().hex

    records = [
        {"url": "https://example.com/one.pdf"},
        {"url": "https://example.com/two.pdf"},
    ]

    async with session_factory() as session:
        job = await create_job(session, job_id, records)

        assert job.id == job_id
        assert job.requested == 2

        result = await session.execute(select(IngestItem).where(IngestItem.job_id == job_id))
        items = result.scalars().all()

        assert len(items) == 2
        assert all(item.status == "queued" for item in items)
        assert {item.record["url"] for item in items} == {
            "https://example.com/one.pdf",
            "https://example.com/two.pdf",
        }


async def test_create_job_without_items(clean_database):
    """Create a job with an empty record list."""
    session_factory = get_session_factory()
    job_id = uuid.uuid4().hex

    async with session_factory() as session:
        job = await create_job(session, job_id, [])

        assert job.id == job_id
        assert job.requested == 0

        result = await session.execute(select(IngestItem).where(IngestItem.job_id == job_id))
        assert result.scalars().all() == []


async def test_get_existing_and_missing_job(clean_database):
    """Retrieve an existing job and handle an unknown job ID."""
    session_factory = get_session_factory()
    job_id = uuid.uuid4().hex

    async with session_factory() as session:
        await create_job(
            session,
            job_id,
            [{"url": "https://example.com/document.pdf"}],
        )

        job = await get_job(session, job_id)
        missing_job = await get_job(session, uuid.uuid4().hex)

        assert job is not None
        assert job.id == job_id
        assert job.requested == 1
        assert missing_job is None


async def test_update_item_status_and_missing_item(clean_database):
    """Update an item and handle an unknown item ID."""
    session_factory = get_session_factory()
    job_id = uuid.uuid4().hex

    async with session_factory() as session:
        await create_job(
            session,
            job_id,
            [{"url": "https://example.com/document.pdf"}],
        )

        result = await session.execute(select(IngestItem).where(IngestItem.job_id == job_id))
        item = result.scalar_one()

        updated = await update_item(
            session,
            item.id,
            status="completed",
            attempts=1,
            pages=3,
        )

        assert updated is not None
        assert updated.status == "completed"
        assert updated.attempts == 1
        assert updated.pages == 3

        missing = await update_item(
            session,
            -1,
            status="failed",
        )
        assert missing is None


async def test_worker_keeps_chunks_when_metadata_extraction_fails(
    clean_database,
    tmp_path,
    monkeypatch,
):
    """Verify chunks remain stored when worker metadata extraction fails."""
    import asyncio
    import uuid
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from sqlalchemy import select

    from kuralgpt.db.ingest_jobs import create_job
    from kuralgpt.db.session import get_session_factory
    from kuralgpt.models import Chunk, Document, IngestItem, Page
    from kuralgpt.workers import ingest

    session_factory = get_session_factory()
    local_file = tmp_path / "sample.pdf"
    local_file.write_bytes(b"sample document")

    async with session_factory() as session:
        document = Document(
            external_id=f"worker-test-{uuid.uuid4().hex}",
            title="Worker Chunk Integration Test",
            doc_type="pdf",
            sha256=uuid.uuid4().hex * 2,
            metadata_={"source": "integration-test"},
        )
        document.pages.append(
            Page(
                page_no=1,
                text="This is real PostgreSQL content for worker chunk testing.",
                headings=["Introduction"],
            )
        )
        session.add(document)
        await session.commit()
        await session.refresh(document)
        document_id = document.id

        job = await create_job(
            session,
            uuid.uuid4().hex,
            [{"path": str(local_file)}],
        )
        result = await session.execute(select(IngestItem).where(IngestItem.job_id == job.id))
        item_id = result.scalar_one().id

    ctx = {
        "settings": SimpleNamespace(
            manifest_file=tmp_path / "manifest.jsonl",
            ingest_rpm=12.0,
            ingest_max_tries=3,
            chunk_strategy="structure",
            chunk_tokens=400,
            chunk_overlap=60,
        ),
        "async_session_factory": session_factory,
        "gateway": object(),
        "ingest_semaphore": asyncio.Semaphore(1),
        "pace_lock": asyncio.Lock(),
        "last_llm_call": 0.0,
        "job_try": 1,
    }

    monkeypatch.setattr(
        ingest,
        "parse_file",
        lambda path: SimpleNamespace(
            pages=[SimpleNamespace(text="Sample page")],
            title="Worker Chunk Integration Test",
        ),
    )
    monkeypatch.setattr(
        ingest,
        "_store_document",
        lambda *args: document_id,
    )
    monkeypatch.setattr(
        ingest,
        "get_document",
        lambda document_id: SimpleNamespace(id=document_id),
    )
    monkeypatch.setattr(
        ingest,
        "document_text",
        lambda document: "Sample document text",
    )
    monkeypatch.setattr(ingest, "load_prompt", lambda *args: "Test prompt")
    monkeypatch.setattr(ingest, "_wait_for_llm_slot", AsyncMock())
    monkeypatch.setattr(
        ingest,
        "extract",
        AsyncMock(
            return_value=SimpleNamespace(
                metadata=None,
                error="Metadata extraction failed",
            )
        ),
    )

    with pytest.raises(ValueError, match="Metadata extraction failed"):
        await ingest.ingest_document(ctx, item_id)

    async with session_factory() as session:
        chunks = list(await session.scalars(select(Chunk).where(Chunk.document_id == document_id)))
        item = await session.get(IngestItem, item_id)

        assert chunks
        assert any("PostgreSQL content" in chunk.text for chunk in chunks)
        assert item is not None
        assert item.status == "failed"


async def test_worker_skips_completed_item(clean_database):
    """A duplicate worker delivery must not process a completed item."""
    import uuid

    from sqlalchemy import select

    from kuralgpt.db.ingest_jobs import create_job
    from kuralgpt.db.session import get_session_factory
    from kuralgpt.models import IngestItem
    from kuralgpt.workers.ingest import ingest_document

    session_factory = get_session_factory()
    job_id = uuid.uuid4().hex

    async with session_factory() as session:
        await create_job(
            session,
            job_id,
            [{"url": "https://example.com/already-done.pdf"}],
        )
        result = await session.execute(select(IngestItem).where(IngestItem.job_id == job_id))
        item = result.scalar_one()
        item.status = "completed"
        await session.commit()
        item_id = item.id

    import asyncio
    from types import SimpleNamespace

    ctx = {
        "settings": SimpleNamespace(ingest_max_tries=3),
        "async_session_factory": session_factory,
        "ingest_semaphore": asyncio.Semaphore(1),
    }
    result = await ingest_document(ctx, item_id)

    assert result == {
        "item_id": item_id,
        "status": "completed",
        "skipped": True,
    }


async def test_worker_requeues_item_after_temporary_fetch_failure(clean_database):
    """Temporary download failures should be requeued for ARQ retry."""
    import asyncio
    import uuid
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from arq import Retry
    from sqlalchemy import select

    from kuralgpt.db.ingest_jobs import create_job
    from kuralgpt.db.session import get_session_factory
    from kuralgpt.models import IngestItem
    from kuralgpt.workers.ingest import ingest_document

    session_factory = get_session_factory()
    job_id = uuid.uuid4().hex

    async with session_factory() as session:
        await create_job(
            session,
            job_id,
            [{"url": "https://example.com/temporary.pdf"}],
        )
        result = await session.execute(select(IngestItem).where(IngestItem.job_id == job_id))
        item_id = result.scalar_one().id

    fetcher = SimpleNamespace(
        fetch_one=AsyncMock(
            return_value=SimpleNamespace(
                status="retry",
                error="Temporary HTTP 503 error",
                path=None,
                http_status=503,
            )
        )
    )

    ctx = {
        "settings": SimpleNamespace(
            manifest_file="manifest.jsonl",
            ingest_max_tries=3,
        ),
        "async_session_factory": session_factory,
        "ingest_semaphore": asyncio.Semaphore(1),
        "fetcher": fetcher,
        "job_try": 1,
    }

    with pytest.raises(Retry):
        await ingest_document(ctx, item_id)

    async with session_factory() as session:
        item = await session.get(IngestItem, item_id)

        assert item is not None
        assert item.status == "queued"
        assert item.attempts == 1
        assert "Temporary HTTP 503 error" in item.error

    fetcher.fetch_one.assert_awaited_once()


async def test_worker_embeds_chunks_after_successful_ingestion(
    clean_database,
    tmp_path,
    monkeypatch,
):
    """Verify successful ingestion embeds and caches the document's chunks."""
    import asyncio
    import uuid
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from sqlalchemy import func, select

    from kuralgpt.db.ingest_jobs import create_job
    from kuralgpt.db.session import get_session_factory
    from kuralgpt.ingest.embed import FakeEmbedder
    from kuralgpt.models import Chunk, Document, EmbeddingCache, IngestItem, Page
    from kuralgpt.workers import ingest

    session_factory = get_session_factory()
    local_file = tmp_path / "embedding-worker-test.pdf"
    local_file.write_bytes(b"embedding worker integration test")

    unique_text = f"Unique embedding integration content {uuid.uuid4().hex}"

    async with session_factory() as session:
        document = Document(
            external_id=f"embedding-worker-{uuid.uuid4().hex}",
            title="Embedding Worker Integration Test",
            doc_type="pdf",
            sha256=uuid.uuid4().hex * 2,
            metadata_={"source": "integration-test"},
        )
        document.pages.append(
            Page(
                page_no=1,
                text=unique_text,
                headings=["Embedding Test"],
            )
        )
        session.add(document)
        await session.commit()
        await session.refresh(document)
        document_id = document.id

        job = await create_job(
            session,
            uuid.uuid4().hex,
            [{"path": str(local_file)}],
        )
        result = await session.execute(select(IngestItem).where(IngestItem.job_id == job.id))
        item_id = result.scalar_one().id

    embedder = FakeEmbedder(dims=768)

    ctx = {
        "settings": SimpleNamespace(
            manifest_file=tmp_path / "manifest.jsonl",
            ingest_rpm=12.0,
            ingest_max_tries=3,
            chunk_strategy="structure",
            chunk_tokens=400,
            chunk_overlap=60,
        ),
        "async_session_factory": session_factory,
        "gateway": object(),
        "ingest_semaphore": asyncio.Semaphore(1),
        "pace_lock": asyncio.Lock(),
        "last_llm_call": 0.0,
        "job_try": 1,
        "embedder": embedder,
    }

    monkeypatch.setattr(
        ingest,
        "parse_file",
        lambda path: SimpleNamespace(
            pages=[SimpleNamespace(text=unique_text)],
            title="Embedding Worker Integration Test",
        ),
    )
    monkeypatch.setattr(
        ingest,
        "_store_document",
        lambda *args: document_id,
    )
    monkeypatch.setattr(
        ingest,
        "get_document",
        lambda document_id: SimpleNamespace(id=document_id),
    )
    monkeypatch.setattr(
        ingest,
        "document_text",
        lambda document: unique_text,
    )
    monkeypatch.setattr(ingest, "load_prompt", lambda *args: "Test prompt")
    monkeypatch.setattr(ingest, "_wait_for_llm_slot", AsyncMock())
    monkeypatch.setattr(ingest, "_refresh_chunk_metadata", AsyncMock())
    monkeypatch.setattr(
        ingest,
        "extract",
        AsyncMock(
            return_value=SimpleNamespace(
                metadata={},
                error=None,
            )
        ),
    )
    monkeypatch.setattr(ingest, "save", lambda *args: None)

    result = await ingest.ingest_document(ctx, item_id)

    assert result["status"] == "completed"
    assert result["document_id"] == document_id

    async with session_factory() as session:
        saved_embeddings = await session.scalar(
            select(func.count())
            .select_from(EmbeddingCache)
            .where(
                EmbeddingCache.model == embedder.model,
                EmbeddingCache.dims == embedder.dims,
            )
        )

        assert saved_embeddings > 0

        indexed_chunks = await session.scalar(
            select(func.count())
            .select_from(Chunk)
            .where(
                Chunk.document_id == document_id,
                Chunk.embedding.is_not(None),
            )
        )

        assert indexed_chunks > 0

    assert embedder.calls > 0
