import asyncio
import json

import httpx
import pytest

from kuralgpt.config import Settings
from kuralgpt.ingest.embed import (
    ApiEmbedder,
    EmbeddingError,
    FakeEmbedder,
    TokenPace,
    build_embedder,
    cosine,
    fit,
)


def test_fit_normalizes_vector():
    vector = fit([3.0, 4.0, 9.0], 2)

    assert vector == pytest.approx([0.6, 0.8])


def test_fit_rejects_short_vector():
    with pytest.raises(EmbeddingError, match="wants 3"):
        fit([1.0, 2.0], 3)


def test_cosine_similarity():
    assert cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)


def test_fake_embedder_is_deterministic():
    embedder = FakeEmbedder(dims=8)

    first = embedder.one("hello world")
    second = embedder.one("hello world")

    assert first == second
    assert len(first) == 8
    assert sum(value * value for value in first) == pytest.approx(1.0)


def test_fake_embedder_tracks_calls_and_texts():
    embedder = FakeEmbedder(dims=8)

    vectors = asyncio.run(embedder.embed(["hello", "world"]))

    assert len(vectors) == 2
    assert embedder.calls == 1
    assert embedder.texts == ["hello", "world"]


def test_api_embedder_sends_correct_request_and_sorts_results():
    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": [0.0, 2.0]},
                    {"index": 0, "embedding": [3.0, 0.0]},
                ]
            },
        )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://example.com",
        ) as client:
            embedder = ApiEmbedder(
                "https://example.com",
                "test-key",
                "test-model",
                2,
                client=client,
            )
            return await embedder.embed(["first", "second"])

    vectors = asyncio.run(run())

    assert captured["body"]["model"] == "test-model"
    assert captured["body"]["dimensions"] == 2
    assert captured["body"]["input"] == ["first", "second"]
    assert vectors[0] == pytest.approx([1.0, 0.0])
    assert vectors[1] == pytest.approx([0.0, 1.0])


def test_api_embedder_uses_query_template_and_truncates_input():
    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"data": [{"index": 0, "embedding": [1.0, 0.0]}]},
        )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://example.com",
        ) as client:
            embedder = ApiEmbedder(
                "https://example.com",
                "test-key",
                "gemini-embedding-2",
                2,
                client=client,
            )
            await embedder.embed(["hello"], query=True)

    asyncio.run(run())

    assert captured["body"]["input"] == ["task: search result | query: hello"]

    captured.clear()

    async def run_long_text():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://example.com",
        ) as client:
            embedder = ApiEmbedder(
                "https://example.com",
                "test-key",
                "test-model",
                2,
                client=client,
            )
            await embedder.embed(["x" * 9000])

    asyncio.run(run_long_text())

    assert len(captured["body"]["input"][0]) == 8000


def test_api_embedder_retries_rate_limit():
    calls = []
    waits = []

    async def no_sleep(seconds):
        waits.append(seconds)

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                429,
                headers={"retry-after": "3"},
                text="Rate limited",
            )
        return httpx.Response(
            200,
            json={"data": [{"index": 0, "embedding": [1.0, 0.0]}]},
        )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://example.com",
        ) as client:
            embedder = ApiEmbedder(
                "https://example.com",
                "test-key",
                "test-model",
                2,
                client=client,
                sleep=no_sleep,
            )
            vectors = await embedder.embed(["hello"])
            return vectors, embedder.requests

    vectors, requests = asyncio.run(run())

    assert len(vectors) == 1
    assert requests == 2
    assert waits[0] == 3.0
    assert abs(waits[1] - 15.0) < 0.01


def test_api_embedder_does_not_retry_unauthorized():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(401, text="Unauthorized")

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://example.com",
        ) as client:
            embedder = ApiEmbedder(
                "https://example.com",
                "test-key",
                "test-model",
                2,
                client=client,
            )
            with pytest.raises(EmbeddingError) as error:
                await embedder.embed(["hello"])
            return error.value

    error = asyncio.run(run())

    assert error.status == 401
    assert len(calls) == 1


def test_api_embedder_falls_back_to_single_requests_after_400():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body["input"])

        if len(body["input"]) > 1:
            return httpx.Response(400, text="Batch unsupported")

        return httpx.Response(
            200,
            json={"data": [{"index": 0, "embedding": [1.0, 0.0]}]},
        )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://example.com",
        ) as client:
            embedder = ApiEmbedder(
                "https://example.com",
                "test-key",
                "test-model",
                2,
                batch=2,
                client=client,
            )
            vectors = await embedder.embed(["first", "second"])
            return vectors, embedder

    vectors, embedder = asyncio.run(run())

    assert len(vectors) == 2
    assert calls == [["first", "second"], ["first"], ["second"]]
    assert embedder.batch == 1


def test_api_embedder_falls_back_when_response_count_is_wrong():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body["input"])

        if len(body["input"]) > 1:
            return httpx.Response(
                200,
                json={"data": [{"index": 0, "embedding": [1.0, 0.0]}]},
            )

        return httpx.Response(
            200,
            json={"data": [{"index": 0, "embedding": [1.0, 0.0]}]},
        )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://example.com",
        ) as client:
            embedder = ApiEmbedder(
                "https://example.com",
                "test-key",
                "test-model",
                2,
                batch=2,
                client=client,
            )
            vectors = await embedder.embed(["first", "second"])
            return vectors, embedder

    vectors, embedder = asyncio.run(run())

    assert len(vectors) == 2
    assert calls == [["first", "second"], ["first"], ["second"]]
    assert embedder.batch == 1


def test_token_pace_waits_when_rate_limit_requires_it():
    current_time = [0.0]
    waits = []

    async def no_sleep(seconds):
        waits.append(seconds)

    pace = TokenPace(
        60,
        clock=lambda: current_time[0],
        sleep=no_sleep,
    )

    async def run():
        await pace.wait(30)
        await pace.wait(30)

    asyncio.run(run())

    assert waits == [30.0]


def test_build_embedder_returns_none_without_api_key():
    settings = Settings(_env_file=None, app_env="ci", embed_api_key="", gemini_api_key="")
    assert build_embedder(settings) is None


def test_build_embedder_uses_configured_settings():
    settings = Settings(
        _env_file=None,
        app_env="ci",
        embed_api_key="test-key",  # pragma: allowlist secret
        embed_model="test-model",
        embed_dims=256,
        embed_batch=8,
    )

    embedder = build_embedder(settings)

    assert isinstance(embedder, ApiEmbedder)
    assert embedder.model == "test-model"
    assert embedder.dims == 256
    assert embedder.batch == 8
