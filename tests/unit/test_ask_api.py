import pytest

from kuralgpt.api.deps import get_gateway
from kuralgpt.llm.gateway import LLMResult, LLMUnavailable


class ScriptedGateway:
    """Small deterministic gateway for testing the ask pipeline."""

    def __init__(
        self, classification="docs", answer="Kindness is an important virtue. [1]", error=None
    ):
        self.classification = classification
        self.answer = answer
        self.error = error
        self.calls = []

    def result(self, text):
        return LLMResult(
            text=text,
            provider="fake",
            model="fake-1",
            tokens_in=12,
            tokens_out=len(text.split()),
            latency_ms=1,
            attempts=1,
            fallback_used=False,
            cost_inr=0.0,
        )

    async def generate(self, messages, *, purpose="chat", prompt_version="", **options):
        self.calls.append(purpose)

        if self.error is not None:
            raise self.error

        if purpose == "classify":
            return self.result(self.classification)

        return self.result(self.answer)

    async def stream(self, messages, *, purpose="chat", prompt_version="", **options):
        self.calls.append(purpose)

        if self.error is not None:
            raise self.error

        for word in self.answer.split():
            yield word + " "

        yield self.result(self.answer)


def use_gateway(client, gateway):
    client.app.dependency_overrides[get_gateway] = lambda: gateway


def test_ask_returns_citations(client):
    gateway = ScriptedGateway()
    use_gateway(client, gateway)

    response = client.post(
        "/v1/ask",
        json={"question": "What is kindness?", "stream": False},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["refused"] is False
    assert data["answer"] == "Kindness is an important virtue. [1]"
    assert data["citations"][0]["document"] == "Guide 1"
    assert gateway.calls == ["classify", "answer"]


@pytest.mark.parametrize("classification", ["personal", "off_topic"])
def test_ask_refuses_non_document_questions(client, classification):
    gateway = ScriptedGateway(classification=classification)
    use_gateway(client, gateway)

    response = client.post(
        "/v1/ask",
        json={"question": "Can you answer this?", "stream": False},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["refused"] is True
    assert data["answer"] == "I don't know based on my documents."
    assert data["route"] == classification
    assert gateway.calls == ["classify"]


def test_ask_refuses_when_no_passage_matches(client):
    client.app.state.fake_search_retriever.results = []
    gateway = ScriptedGateway()
    use_gateway(client, gateway)

    response = client.post(
        "/v1/ask",
        json={"question": "What is kindness?", "stream": False},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["refused"] is True
    assert data["answer"] == "I don't know based on my documents."
    assert gateway.calls == ["classify"]


def test_ask_marks_not_in_sources_as_refusal(client):
    gateway = ScriptedGateway(answer="I don't know based on my documents.")
    use_gateway(client, gateway)

    response = client.post(
        "/v1/ask",
        json={"question": "What is kindness?", "stream": False},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["refused"] is True
    assert data["answer"] == "I don't know based on my documents."


def test_ask_withholds_unsupported_answer(client):
    gateway = ScriptedGateway(answer="Kindness is an important virtue. [7]")
    use_gateway(client, gateway)

    response = client.post(
        "/v1/ask",
        json={"question": "What is kindness?", "stream": False},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["refused"] is True
    assert data["answer"] == "I don't know based on my documents."
    assert data["grounding"]["unknown_sources"] == [7]


def test_ask_stream_returns_verified_answer(client):
    gateway = ScriptedGateway()
    use_gateway(client, gateway)

    response = client.post(
        "/v1/ask",
        json={"question": "What is kindness?", "stream": True},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "Kindness is an important virtue." in response.text
    assert "event: done" in response.text
    assert '"refused": false' in response.text


def test_ask_returns_503_when_model_is_unavailable(client):
    gateway = ScriptedGateway(error=LLMUnavailable("No model available"))
    use_gateway(client, gateway)

    response = client.post(
        "/v1/ask",
        json={"question": "What is kindness?", "stream": False},
    )

    assert response.status_code == 503
