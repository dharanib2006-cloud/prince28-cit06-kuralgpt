"""Estimate vector storage and embedding capacity from the current corpus."""

import argparse
import asyncio
from pathlib import Path

from sqlalchemy import distinct, func, select

from kuralgpt.config import get_settings
from kuralgpt.db.session import get_engine, get_session_factory
from kuralgpt.models import Chunk, Page

MARKER_START = "<!-- vectors:start -->"
MARKER_END = "<!-- vectors:end -->"


def mb(byte_count: int) -> float:
    return byte_count / 1_000_000


async def measure(strategy: str) -> dict[str, int]:
    factory = get_session_factory()

    async with factory() as session:
        base = select(Chunk).where(Chunk.strategy == strategy, Chunk.kind != "parent").subquery()

        chunks = await session.scalar(select(func.count()).select_from(base))
        unique_hashes = await session.scalar(
            select(func.count(distinct(Chunk.sha256))).where(
                Chunk.strategy == strategy,
                Chunk.kind != "parent",
            )
        )
        tokens = await session.scalar(
            select(func.coalesce(func.sum(Chunk.tokens), 0)).where(
                Chunk.strategy == strategy,
                Chunk.kind != "parent",
            )
        )
        documents = await session.scalar(
            select(func.count(distinct(Chunk.document_id))).where(
                Chunk.strategy == strategy,
                Chunk.kind != "parent",
            )
        )
        pages = await session.scalar(
            select(func.count(distinct(Page.id)))
            .join(Chunk, Chunk.document_id == Page.document_id)
            .where(
                Chunk.strategy == strategy,
                Chunk.kind != "parent",
                Page.page_no >= Chunk.page_no,
                Page.page_no <= func.coalesce(Chunk.page_end, Chunk.page_no),
            )
        )

    return {
        "chunks": chunks or 0,
        "unique_vectors": unique_hashes or 0,
        "tokens": tokens or 0,
        "documents": documents or 0,
        "pages": pages or 0,
    }


def vector_bytes(count: int, dimensions: int) -> int:
    return count * dimensions * 4


def make_report(
    stats: dict[str, int],
    settings,
    full_pages: int,
    price_per_million_tokens: float | None,
) -> str:
    pages = stats["pages"]
    scale = full_pages / pages if pages else 0
    projected_vectors = round(stats["unique_vectors"] * scale)
    projected_tokens = round(stats["tokens"] * scale)
    projected_chunks = round(stats["chunks"] * scale)

    lines = [
        "## Vector Capacity Estimate",
        "",
        f"- Chunk strategy: `{settings.chunk_strategy}`",
        f"- Current embedding model: `{settings.embed_model}`",
        f"- Current dimensions: **{settings.embed_dims:,}**",
        f"- Current corpus documents: **{stats['documents']:,}**",
        f"- Current parsed pages represented by chunks: **{pages:,}**",
        f"- Current non-parent chunks: **{stats['chunks']:,}**",
        f"- Current unique embeddable texts / vectors: **{stats['unique_vectors']:,}**",
        f"- Current chunk tokens: **{stats['tokens']:,}**",
        f"- Full-corpus planning target: **{full_pages:,} pages**",
        "",
        "### Estimated vector storage (float32, raw values only)",
        "",
        "| Dimensions | Current corpus | Target corpus |",
        "|---:|---:|---:|",
    ]

    for dimensions in (settings.embed_dims, 3072, 256):
        current = mb(vector_bytes(stats["unique_vectors"], dimensions))
        target = mb(vector_bytes(projected_vectors, dimensions))
        lines.append(f"| {dimensions:,} | {current:.2f} MB | {target:.2f} MB |")

    lines.extend(
        [
            "",
            "### Full-corpus projection",
            "",
            f"- Estimated non-parent chunks: **{projected_chunks:,}**",
            f"- Estimated unique vectors: **{projected_vectors:,}**",
            f"- Estimated tokens: **{projected_tokens:,}**",
            f"- Projection multiplier: **{scale:.2f}×**",
            "",
            "### Embedding cost estimate",
            "",
        ]
    )

    if price_per_million_tokens is None:
        lines.append(
            "No price-per-million-tokens assumption was supplied; API cost is not estimated."
        )
    else:
        usd = projected_tokens * price_per_million_tokens / 1_000_000
        inr = usd * settings.usd_inr
        lines.append(f"- Assumed price: **${price_per_million_tokens:.4f} per million tokens**")
        lines.append(f"- Estimated target cost: **${usd:.4f} (₹{inr:,.2f})**")

    lines.extend(
        [
            "",
            "> Storage estimates include raw float32 vector values only. Database row, "
            "index, metadata and replication overhead are excluded. The target projection "
            "assumes the current corpus has a representative page-to-chunk ratio.",
        ]
    )
    return "\n".join(lines)


def update_capacity_file(path: Path, report: str) -> None:
    existing = path.read_text(encoding="utf-8") if path.exists() else "# KuralGPT Capacity Report\n"

    block = f"{MARKER_START}\n{report}\n{MARKER_END}"

    if MARKER_START in existing and MARKER_END in existing:
        before, remainder = existing.split(MARKER_START, 1)
        _, after = remainder.split(MARKER_END, 1)
        updated = f"{before}{block}{after}"
    else:
        updated = f"{existing.rstrip()}\n\n{block}\n"

    path.write_text(updated, encoding="utf-8")


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    engine = get_engine()

    try:
        stats = await measure(args.strategy or settings.chunk_strategy)
    finally:
        await engine.dispose()

    if stats["pages"] == 0:
        print("No pages were found for this chunk strategy. No report was written.")
        return 1

    report = make_report(
        stats,
        settings,
        args.full_pages,
        args.price_per_million_tokens,
    )

    print("\n" + report)
    if args.write:
        update_capacity_file(Path(args.output), report)
        print(f"\nUpdated vector section in {args.output}")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full-pages", type=int, default=3000)
    parser.add_argument("--strategy", choices=("fixed", "structure"))
    parser.add_argument("--price-per-million-tokens", type=float)
    parser.add_argument("--output", default="docs/CAPACITY.md")
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write the vector section into the capacity report.",
    )
    args = parser.parse_args()

    if args.full_pages < 1:
        parser.error("--full-pages must be greater than zero")
    if args.price_per_million_tokens is not None and args.price_per_million_tokens < 0:
        parser.error("--price-per-million-tokens cannot be negative")

    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
