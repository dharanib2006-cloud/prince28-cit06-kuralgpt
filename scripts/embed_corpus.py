"""Embed every chunk that has no vector yet. Safe to stop and run again.

    uv run python scripts/embed_corpus.py --limit 32
    uv run python scripts/embed_corpus.py
    uv run python scripts/embed_corpus.py --reindex

Vectors go to embedding_cache, keyed by text hash, model and dimensions.
Cached vectors for the configured model are copied into chunks.embedding.
"""

import argparse
import asyncio
import sys
import time

from kuralgpt.config import get_settings
from kuralgpt.db.session import get_engine, get_session_factory
from kuralgpt.ingest.embed import (
    EmbeddingError,
    TokenPace,
    build_embedder,
    cache_counts,
    embed_chunks,
)
from kuralgpt.retrieval.vector import clear_embeddings, index_embeddings


async def main_async(args: argparse.Namespace) -> int:
    settings = get_settings()
    embedder = build_embedder(settings, args.model, args.dims)

    if embedder is None:
        print("No GEMINI_API_KEY (or EMBED_API_KEY) in .env: nothing can be embedded.")
        return 1

    strategy = args.strategy or settings.chunk_strategy
    engine = get_engine()
    started = time.perf_counter()
    made = None

    def progress(done: int, total: int) -> None:
        print(f"... {done} of {total}", flush=True)

    try:
        async with get_session_factory()() as session:
            before = await cache_counts(session, embedder, strategy)
            print(
                f"{embedder.model} ({embedder.dims} numbers), strategy {strategy}: "
                f"{before['texts']} chunk texts, {before['cached']} in the cache, "
                f"{before['missing']} to embed"
            )

            try:
                made = await embed_chunks(
                    session,
                    embedder,
                    strategy,
                    batch=settings.embed_batch,
                    pace=TokenPace(args.tpm or settings.embed_tpm),
                    limit=args.limit,
                    progress=progress,
                )
            except EmbeddingError as error:
                print(f"\nStopped: {error}\nWhat was embedded so far is saved. Run it again.")
                return 1

            mine = (embedder.model, embedder.dims) == (
                settings.embed_model,
                settings.embed_dims,
            )

            if mine and strategy == settings.chunk_strategy:
                if args.reindex:
                    cleared = await clear_embeddings(session)
                    print(f"cleared {cleared} old vector(s)")

                indexed = await index_embeddings(
                    session,
                    embedder.model,
                    embedder.dims,
                    strategy,
                )
                print(f"indexed={indexed} chunk(s) now have a vector in chunks.embedding")

    finally:
        await engine.dispose()
        if hasattr(embedder, "aclose"):
            await embedder.aclose()

    seconds = time.perf_counter() - started
    megabytes = made["embedded"] * embedder.dims * 4 / 1e6
    requests = getattr(embedder, "requests", made["batches"])

    print(
        f"embedded={made['embedded']} tokens={made['tokens']:,} "
        f"requests={requests} seconds={seconds:.0f} "
        f"new_vectors_mb={megabytes:.1f}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", help="default: EMBED_MODEL. 'local:<name>' runs on your CPU")
    parser.add_argument("--dims", type=int, help="vector size (default: EMBED_DIMS)")
    parser.add_argument("--strategy", help="default: CHUNK_STRATEGY")
    parser.add_argument("--limit", type=int, default=0, help="embed at most this many chunks")
    parser.add_argument("--tpm", type=int, help="tokens a minute (default: EMBED_TPM)")
    parser.add_argument(
        "--reindex", action="store_true", help="clear existing vectors before indexing"
    )
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
