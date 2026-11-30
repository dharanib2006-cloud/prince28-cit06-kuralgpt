"""Build chunks for parsed documents using the selected strategy."""

import argparse
import asyncio
import time

from kuralgpt.config import get_settings
from kuralgpt.db.chunks import ChunkRepository
from kuralgpt.db.session import get_session_factory
from kuralgpt.ingest.chunk import chunk_pages


async def run(strategy: str, rebuild: bool, limit: int | None) -> None:
    settings = get_settings()
    started = time.time()
    processed = 0
    total_chunks = 0

    factory = get_session_factory()

    async with factory() as session:
        repository = ChunkRepository(session)
        documents = await repository.todo(strategy, rebuild=rebuild)

        if limit is not None:
            documents = documents[:limit]

        if not documents:
            print(f"Nothing to do for strategy: {strategy}")
            return

        print(f"Documents to process: {len(documents)}")

        for index, document in enumerate(documents, start=1):
            try:
                pages = await repository.pages(document.id)

                if not pages:
                    print(f"SKIPPED [{index}/{len(documents)}]: {document.title} (no pages)")
                    continue

                pieces = chunk_pages(
                    pages,
                    strategy=strategy,
                    max_tokens=settings.chunk_tokens,
                    overlap=settings.chunk_overlap,
                )

                count = await repository.replace(document, strategy, pieces)
                processed += 1
                total_chunks += count

                print(f"[{index}/{len(documents)}] {document.title}: {count} chunks")

            except Exception:
                await session.rollback()
                raise

    elapsed = time.time() - started
    print("\n========== CHUNKING SUMMARY ==========")
    print(f"Strategy: {strategy}")
    print(f"Documents processed: {processed}")
    print(f"Chunks created: {total_chunks}")
    print(f"Seconds: {elapsed:.1f}")
    print("======================================")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build chunks for parsed KuralGPT documents.")
    parser.add_argument(
        "--strategy",
        choices=("fixed", "structure"),
        default="structure",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Replace existing chunks for this strategy.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of documents to process.",
    )
    args = parser.parse_args()

    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be greater than 0")

    asyncio.run(run(args.strategy, args.rebuild, args.limit))


if __name__ == "__main__":
    main()
