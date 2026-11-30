"""Report chunk statistics and show a repeatable sample."""

import argparse
import asyncio

from kuralgpt.config import get_settings
from kuralgpt.db.chunks import ChunkRepository
from kuralgpt.db.session import get_session_factory


async def run(strategy: str, limit_tokens: int, sample_count: int, seed: int) -> None:
    factory = get_session_factory()

    async with factory() as session:
        repository = ChunkRepository(session)

        stats = await repository.stats(strategy, limit_tokens)
        samples = await repository.sample(strategy, sample_count, seed)

    print("\n========== CHUNK STATISTICS ==========")
    print(f"Strategy:   {stats['strategy']}")
    print(f"Documents:  {stats['documents']}")
    print(f"Chunks:     {stats['chunks']}")
    print(f"Parents:    {stats['parents']}")
    print(f"Total tokens: {stats['tokens']}")
    print(f"Biggest document: {stats['biggest']}")
    print(f"Chunk kinds: {stats['kinds']}")
    print("\nToken distribution:")
    print(f"  Minimum: {stats['min']}")
    print(f"  P10:     {stats['p10']}")
    print(f"  Median:  {stats['median']}")
    print(f"  P90:     {stats['p90']}")
    print(f"  Maximum: {stats['max']}")
    print(f"  Tiny (<20 tokens): {stats['tiny']}")
    print(f"  Over limit (>{limit_tokens}): {stats['over']}")
    print(f"  Duplicate hashes: {stats['duplicates']}")
    print(f"  Histogram: {stats['histogram']}")
    print("======================================")

    print(f"\n========== SAMPLE ({len(samples)} chunks) ==========")
    for index, item in enumerate(samples, start=1):
        print(f"\n--- Sample {index} ---")
        print(f"Document: {item['document']}")
        print(f"Page:     {item['page']}")
        print(f"Headings: {item['headings']}")
        print(f"Kind:     {item['kind']}")
        print(f"Tokens:   {item['tokens']}")
        print(f"Text:\n{item['text']}")
    print("======================================")


def main() -> None:
    settings = get_settings()

    parser = argparse.ArgumentParser(description="Show statistics and samples for KuralGPT chunks.")
    parser.add_argument(
        "--strategy",
        choices=("fixed", "structure"),
        default=settings.chunk_strategy,
    )
    parser.add_argument(
        "--limit-tokens",
        type=int,
        default=settings.chunk_tokens,
        help="Token limit used to count oversized chunks.",
    )
    parser.add_argument(
        "--sample",
        type=int,
        default=5,
        help="Number of sample chunks to display.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for repeatable samples.",
    )
    args = parser.parse_args()

    if args.limit_tokens < 1:
        parser.error("--limit-tokens must be greater than 0")
    if args.sample < 0:
        parser.error("--sample cannot be negative")

    asyncio.run(run(args.strategy, args.limit_tokens, args.sample, args.seed))


if __name__ == "__main__":
    main()
