import argparse
import asyncio

from kuralgpt.config import get_settings
from kuralgpt.db.session import get_engine, get_session_factory
from kuralgpt.ingest.embed import (
    EmbeddingError,
    TokenPace,
    build_embedder,
    cache_counts,
    embed_chunks,
)


async def run(model: str, limit: int) -> int:
    settings = get_settings()
    name, separator, size = model.partition("@")
    embedder = build_embedder(settings, name, int(size) if separator else None)

    if embedder is None:
        print("No embedding API key configured.")
        return 1

    # Avoid repeated retries when the embedding API quota is exhausted.
    if hasattr(embedder, "_max_attempts"):
        embedder._max_attempts = 1

    engine = get_engine()

    try:
        async with get_session_factory()() as session:
            before = await cache_counts(session, embedder, settings.chunk_strategy)
            print(f"Cached before: {before['cached']} / {before['texts']}")
            print(f"Preparing up to {limit} missing texts.")

            try:
                result = await embed_chunks(
                    session,
                    embedder,
                    settings.chunk_strategy,
                    batch=settings.embed_batch,
                    pace=TokenPace(settings.embed_tpm),
                    limit=limit,
                )
            except EmbeddingError as error:
                after = await cache_counts(session, embedder, settings.chunk_strategy)
                print(f"Embedding stopped: {error}")
                print(f"Cached now: {after['cached']} / {after['texts']}")
                print("Successfully committed batches are preserved.")
                return 1

            after = await cache_counts(session, embedder, settings.chunk_strategy)
            print(f"Embedded this run: {result['embedded']}")
            print(f"API attempts: {getattr(embedder, 'requests', 'local')}")
            print(f"Cached now: {after['cached']} / {after['texts']}")
            print(f"Remaining: {after['missing']}")

    finally:
        if hasattr(embedder, "aclose"):
            await embedder.aclose()
        await engine.dispose()

    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model")
    parser.add_argument("--limit", type=int, default=800)
    args = parser.parse_args()

    if args.limit < 1:
        parser.error("--limit must be positive")

    raise SystemExit(asyncio.run(run(args.model, args.limit)))


if __name__ == "__main__":
    main()
