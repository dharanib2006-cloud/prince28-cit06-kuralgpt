"""Tests for the semantic search API."""

from fastapi.testclient import TestClient

from kuralgpt.api.main import create_app
from kuralgpt.config import Settings


def test_search_returns_results(client):
    response = client.get(
        "/v1/search",
        params={"q": "kindness"},
    )

    assert response.status_code == 200
    data = response.json()

    assert data["query"] == "kindness"
    assert data["total"] == 2
    assert len(data["items"]) == 2
    assert data["items"][0]["document"] == "Guide 1"
    assert "snippet" in data["items"][0]
    assert "score" in data["items"][0]


def test_search_forwards_result_limit(client):
    response = client.get(
        "/v1/search",
        params={"q": "kindness", "k": 1},
    )

    assert response.status_code == 200
    assert response.json()["total"] == 1

    retriever = client.app.state.fake_search_retriever
    assert retriever.last_k == 1


def test_search_forwards_metadata_filters(client):
    response = client.get(
        "/v1/search",
        params={
            "q": "virtue",
            "paal": "Arathupaal",
            "language": "Tamil",
        },
    )

    assert response.status_code == 200

    retriever = client.app.state.fake_search_retriever
    assert retriever.last_question == "virtue"
    assert retriever.last_filters == {
        "paal": "Arathupaal",
        "language": "Tamil",
    }


def test_search_handles_no_results(client):
    retriever = client.app.state.fake_search_retriever
    retriever.results = []

    response = client.get(
        "/v1/search",
        params={"q": "unknown topic"},
    )

    assert response.status_code == 200
    assert response.json()["total"] == 0
    assert response.json()["items"] == []


def test_search_requires_question(client):
    response = client.get("/v1/search")

    assert response.status_code == 422


def test_search_rejects_invalid_result_limit(client):
    response = client.get(
        "/v1/search",
        params={"q": "kindness", "k": 0},
    )

    assert response.status_code == 422


def test_search_without_embedder_returns_503_but_health_works():
    settings = Settings(
        app_env="ci",
        embed_api_key="",
        gemini_api_key="",
    )
    app = create_app(settings)

    with TestClient(app) as test_client:
        search_response = test_client.get(
            "/v1/search",
            params={"q": "kindness"},
        )
        health_response = test_client.get("/health")

    assert search_response.status_code == 503
    assert "embedding model" in search_response.json()["detail"].lower()
    assert health_response.status_code == 200


def test_search_rejects_unknown_query_parameter(client):
    response = client.get(
        "/v1/search",
        params={"q": "kindness", "Bad-Name": "1"},
    )

    assert response.status_code == 400
    assert "Bad-Name" in response.json()["detail"]
