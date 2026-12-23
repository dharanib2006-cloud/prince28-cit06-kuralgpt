from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from kuralgpt.api.deps import get_answerer, get_db_session
from kuralgpt.llm.gateway import LLMUnavailable
from kuralgpt.rag.answer import Answer, Answerer

router = APIRouter(tags=["ask"])


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    stream: bool = True
    filters: dict[str, str] | None = None


def sse(data: dict[str, Any], event: str = "") -> str:
    """Build one server-sent event."""
    import json

    head = f"event: {event}\n" if event else ""
    return f"{head}data: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/ask")
async def ask(
    body: AskRequest,
    session: AsyncSession = Depends(get_db_session),
    answerer: Answerer = Depends(get_answerer),
):
    """Return an answer grounded in retrieved KuralGPT documents."""
    question = body.question.strip()

    if not question:
        raise HTTPException(
            status_code=422,
            detail="Question must not be blank.",
        )

    if not body.stream:
        try:
            answer = await answerer.ask(
                session,
                question,
                filters=body.filters,
            )
        except LLMUnavailable as exc:
            raise HTTPException(
                status_code=503,
                detail=f"No model could answer: {exc}",
            ) from exc

        return answer.public()

    stream = answerer.stream(
        session,
        question,
        filters=body.filters,
    )

    try:
        first = await anext(stream)
    except LLMUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail=f"No model could answer: {exc}",
        ) from exc

    async def events() -> AsyncIterator[str]:
        item = first

        try:
            while True:
                if isinstance(item, Answer):
                    yield sse(item.public(), event="done")
                    return

                yield sse({"delta": item})
                item = await anext(stream)

        except LLMUnavailable as exc:
            yield sse({"detail": str(exc)}, event="error")

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
