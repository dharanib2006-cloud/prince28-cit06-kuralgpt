"""Semantic search API."""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from kuralgpt.api.deps import get_db_session, get_retriever
from kuralgpt.retrieval.retriever import Retriever

router = APIRouter(prefix="/v1/search", tags=["search"])


@router.get("")
async def search(
    request: Request,
    q: str = Query(..., min_length=1, max_length=2000),
    k: int = Query(default=5, ge=1, le=50),
    paal: str | None = Query(default=None),
    adhikaram: str | None = Query(default=None),
    language: str | None = Query(default=None),
    commentator: str | None = Query(default=None),
    doc_kind: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db_session),
    retriever: Retriever = Depends(get_retriever),
) -> dict:
    """Search indexed document chunks using semantic similarity."""

    allowed_parameters = {"q", "k", "paal", "adhikaram", "language", "commentator", "doc_kind"}
    unknown_parameters = sorted(set(request.query_params.keys()) - allowed_parameters)

    if unknown_parameters:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown query parameter(s): {', '.join(unknown_parameters)}",
        )

    question = q.strip()

    if not question:
        return {
            "query": q,
            "total": 0,
            "items": [],
        }

    filters = {
        key: value
        for key, value in {
            "paal": paal,
            "adhikaram": adhikaram,
            "language": language,
            "commentator": commentator,
            "doc_kind": doc_kind,
        }.items()
        if value is not None and value.strip()
    }

    hits = await retriever.search(
        session,
        question,
        k=k,
        filters=filters or None,
    )

    return {
        "query": question,
        "total": len(hits),
        "items": [hit.public() for hit in hits],
    }
