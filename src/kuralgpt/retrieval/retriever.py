"""Question embedding and vector retrieval."""

from kuralgpt.ingest.embed import Embedder
from kuralgpt.retrieval.vector import Hit, vector_search


class Retriever:
    """Embed a question and retrieve its nearest matching chunks."""

    def __init__(
        self,
        embedder: Embedder,
        strategy: str = "structure",
    ):
        self.embedder = embedder
        self.strategy = strategy

    async def search(
        self,
        session,
        question: str,
        *,
        k: int = 5,
        filters: dict[str, str] | None = None,
        ef_search: int | None = None,
    ) -> list[Hit]:
        """Embed the question and search the stored chunk vectors."""

        question = question.strip()

        if not question:
            return []

        vectors = await self.embedder.embed(
            [question],
            query=True,
        )

        if not vectors or not vectors[0]:
            return []

        return await vector_search(
            session,
            vectors[0],
            strategy=self.strategy,
            k=k,
            filters=filters,
            ef_search=ef_search,
        )
