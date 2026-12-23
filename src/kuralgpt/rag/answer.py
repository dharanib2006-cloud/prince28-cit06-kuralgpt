"""Retrieve, answer, and verify questions against KuralGPT documents."""

from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from kuralgpt.llm.classify import classify
from kuralgpt.llm.gateway import LLMGateway, LLMResult
from kuralgpt.rag.grounding import REFUSAL, Report, check
from kuralgpt.retrieval.retriever import Retriever

REASONS = {
    "personal": "This needs live or personal information, which no document contains.",
    "off_topic": "This question is outside what my documents cover.",
    "no_match": "No passage in my documents is close enough to this question.",
    "not_in_sources": "The passages found don't contain the answer.",
    "ungrounded": "The draft answer was not supported by its sources, so it was withheld.",
}


@dataclass
class AskConfig:
    """Settings controlling retrieval and answer generation."""

    prompt: str
    version: str
    k: int = 5
    min_score: float = 0.35
    router: tuple[str, str] | None = None


@dataclass
class Answer:
    """Answer returned by the KuralGPT pipeline."""

    question: str
    answer: str
    refused: bool
    reason: str = ""
    citations: list[dict[str, Any]] = field(default_factory=list)
    hits: list[Any] = field(default_factory=list)
    route: str = "docs"
    grounding: dict[str, Any] = field(default_factory=dict)
    llm: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        """Return the safe API response."""
        return {
            "question": self.question,
            "answer": self.answer,
            "refused": self.refused,
            "reason": REASONS.get(self.reason, self.reason),
            "citations": self.citations,
            "route": self.route,
            "grounding": self.grounding,
            "llm": self.llm,
        }


def number_sources(hits: list, chars: int = 2400) -> str:
    """Give each retrieved passage a number for the answer prompt."""
    blocks = []

    for number, hit in enumerate(hits, start=1):
        headings = " > ".join(hit.headings or [])
        body = hit.text[:chars]

        blocks.append(
            f'<source id="{number}" document="{hit.document}" '
            f'page="{hit.page_no}" section="{headings}">\n'
            f"{body}\n"
            f"</source>"
        )

    return "\n\n".join(blocks)


def build_messages(prompt: str, question: str, hits: list) -> list[dict[str, str]]:
    """Build messages containing only the retrieved source passages."""
    sources = number_sources(hits)

    return [
        {"role": "system", "content": prompt},
        {
            "role": "user",
            "content": (
                f"<sources>\n{sources}\n</sources>\n\n<question>\n{question.strip()}\n</question>"
            ),
        },
    ]


def make_citations(report: Report, hits: list) -> list[dict[str, Any]]:
    """Convert cited source numbers into public citation details."""
    result = []

    for number in report.cited:
        if number < 1 or number > len(hits):
            continue

        hit = hits[number - 1]
        public = hit.public(snippet=240)

        result.append(
            {
                "document": public["document"],
                "url": public["url"],
                "page": public["page"],
                "headings": public["headings"],
                "snippet": public["snippet"],
            }
        )

    return result


def llm_summary(result: LLMResult) -> dict[str, Any]:
    """Return model usage details without exposing the generated text twice."""
    data = asdict(result)
    data.pop("text", None)
    return data


class Answerer:
    """Retrieve passages, generate an answer, and verify its citations."""

    def __init__(
        self,
        retriever: Retriever,
        gateway: LLMGateway,
        config: AskConfig,
    ):
        self.retriever = retriever
        self.gateway = gateway
        self.config = config

    async def route(self, question: str) -> tuple[str, dict[str, Any]]:
        """Classify the question when routing is enabled."""
        if self.config.router is None:
            return "docs", {}

        prompt, version = self.config.router
        label, result = await classify(
            self.gateway,
            prompt,
            version,
            question,
        )

        if label not in {"docs", "personal", "off_topic"}:
            label = "docs"

        return label, llm_summary(result)

    async def prepare(
        self,
        session: AsyncSession,
        question: str,
        filters: dict[str, str] | None = None,
    ):
        """Route the question and retrieve sufficiently relevant passages."""
        route, route_usage = await self.route(question)

        if route != "docs":
            return None, Answer(
                question=question,
                answer=REFUSAL,
                refused=True,
                reason=route,
                route=route,
                llm=route_usage,
            )

        hits = await self.retriever.search(
            session,
            question,
            k=self.config.k,
            filters=filters,
        )

        if not hits or max(hit.score for hit in hits) < self.config.min_score:
            return None, Answer(
                question=question,
                answer=REFUSAL,
                refused=True,
                reason="no_match",
                hits=hits,
                route=route,
                llm=route_usage,
            )

        messages = build_messages(self.config.prompt, question, hits)
        return (hits, messages, route_usage), None

    def finish(
        self,
        question: str,
        draft: str,
        hits: list,
        route_usage: dict[str, Any],
        result: LLMResult,
    ) -> Answer:
        """Check the generated answer and withhold unsupported drafts."""
        sources = {number: hit.text for number, hit in enumerate(hits, start=1)}
        report = check(draft, sources)

        if report.refused:
            return Answer(
                question=question,
                answer=REFUSAL,
                refused=True,
                reason="not_in_sources",
                hits=hits,
                route="docs",
                grounding=report.summary(),
                llm=route_usage | llm_summary(result),
            )

        if not report.grounded:
            return Answer(
                question=question,
                answer=REFUSAL,
                refused=True,
                reason="ungrounded",
                hits=hits,
                route="docs",
                grounding=report.summary(),
                llm=route_usage | llm_summary(result),
            )

        return Answer(
            question=question,
            answer=draft,
            refused=False,
            citations=make_citations(report, hits),
            hits=hits,
            route="docs",
            grounding=report.summary(),
            llm=route_usage | llm_summary(result),
        )

    async def ask(
        self,
        session: AsyncSession,
        question: str,
        filters: dict[str, str] | None = None,
    ) -> Answer:
        """Generate one grounded answer."""
        prepared, refusal = await self.prepare(session, question, filters)

        if refusal is not None:
            return refusal

        hits, messages, route_usage = prepared
        result = await self.gateway.generate(
            messages,
            purpose="answer",
            prompt_version=self.config.version,
            temperature=0,
        )

        return self.finish(
            question,
            result.text,
            hits,
            route_usage,
            result,
        )

    async def stream(
        self,
        session: AsyncSession,
        question: str,
        filters: dict[str, str] | None = None,
    ) -> AsyncIterator[str | Answer]:
        """Verify the complete draft before exposing any answer text."""
        prepared, refusal = await self.prepare(session, question, filters)

        if refusal is not None:
            yield refusal
            return

        hits, messages, route_usage = prepared
        pieces = []
        result = None

        async for item in self.gateway.stream(
            messages,
            purpose="answer",
            prompt_version=self.config.version,
            temperature=0,
        ):
            if isinstance(item, LLMResult):
                result = item
            else:
                pieces.append(item)

        if result is None:
            raise RuntimeError("The answer stream ended without usage information.")

        answer = self.finish(
            question,
            "".join(pieces),
            hits,
            route_usage,
            result,
        )

        if not answer.refused:
            yield answer.answer

        yield answer
