"""Integration tests for retrieval and grounded answer generation."""

import pytest
from fastapi.testclient import TestClient

from kuralgpt.api.main import create_app
from kuralgpt.config import get_settings
from kuralgpt.db.session import get_session_factory
from kuralgpt.llm.gateway import LLMResult
from kuralgpt.models import Chunk, Document
from kuralgpt.retrieval.retriever import Retriever

DIMS = 768


def make_vector(index: int) -> list[float]:
    vector = [0.0] * DIMS
    vector[index] = 1.0
    return vector


class FixedEmbedder:
    """Return a deterministic 768-dimensional query embedding."""

    model = "answer-flow-test-model"
    dims = DIMS

    async def embed(self, texts: list[str], *, query: bool = False):
        return [make_vector(0) for _ in texts]


class FakeAnswerGateway:
    """Return a docs route and a source-grounded answer."""

    async def generate(
        self,
        messages,
        *,
        purpose="chat",
        prompt_version="",
        **options,
    ):
        if purpose == "classify":
            text = "docs"
        elif purpose == "answer":
            text = "Kindness makes a person valuable. [1]"
        else:
            text = "docs"

        return LLMResult(
            text=text,
            provider="fake",
            model="fake-model",
            tokens_in=10,
            tokens_out=10,
            latency_ms=1,
            attempts=1,
            fallback_used=False,
            cost_inr=0.0,
        )


async def create_answer_data():
    """Insert one document and one embedded chunk."""

    async with get_session_factory()() as session:
        document = Document(
            external_id="answer-flow-integration-test",
            title="Kindness Test Document",
            doc_type="pdf",
            sha256="a" * 64,
            metadata_={"source": "integration-test"},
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
            headings=["Kindness"],
            metadata_={"topic": "kindness"},
            tokens=10,
            sha256="b" * 64,
            text="Kindness makes a person valuable.",
            embedding=make_vector(0),
        )
        session.add(chunk)
        await session.commit()

        return document.id


@pytest.mark.asyncio(loop_scope="session")
async def test_retriever_finds_the_expected_page(clean_database):
    await create_answer_data()

    retriever = Retriever(
        FixedEmbedder(),
        strategy="structure",
    )

    async with get_session_factory()() as session:
        hits = await retriever.search(
            session,
            "What makes a person valuable?",
            k=5,
        )

    assert hits
    assert hits[0].text == "Kindness makes a person valuable."
    assert hits[0].page_no == 1


@pytest.mark.asyncio(loop_scope="session")
async def test_ask_returns_a_grounded_page_citation(
    clean_database,
    monkeypatch,
):
    await create_answer_data()

    import kuralgpt.api.main as api_main

    monkeypatch.setattr(
        api_main,
        "build_embedder",
        lambda settings: FixedEmbedder(),
    )
    monkeypatch.setattr(
        api_main,
        "create_gateway",
        lambda settings: FakeAnswerGateway(),
    )

    app = create_app(get_settings())

    with TestClient(app) as client:
        response = client.post(
            "/v1/ask",
            json={
                "question": "What makes a person valuable?",
                "stream": False,
            },
        )

    assert response.status_code == 200

    body = response.json()

    assert body["refused"] is False
    assert "Kindness makes a person valuable." in body["answer"]
    assert body["citations"]
    assert body["citations"][0]["page"] == 1
    assert body["citations"][0]["document"] == "Kindness Test Document"
