"""Compare exact vector search with HNSW recall and latency.

Run:
    uv run python eval/index_bench.py
    uv run python eval/index_bench.py --ef 10 40 200 --queries 100
"""

import argparse
import asyncio
import random
import re
import statistics
import sys
import time
from pathlib import Path

from sqlalchemy import select, text

from kuralgpt.config import get_settings
from kuralgpt.db.session import get_engine, get_session_factory
from kuralgpt.models import Chunk

START = "<!-- index:start -->"
END = "<!-- index:end -->"

SQL = (
    "SELECT id FROM chunks "
    "WHERE embedding IS NOT NULL AND strategy = :strategy "
    "ORDER BY embedding <=> CAST(:q AS vector) LIMIT :k"
)


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]


async def timed(session, settings_sql: list[str], params: dict):
    async with session.begin():
        for statement in settings_sql:
            await session.execute(text(statement))

        started = time.perf_counter()
        result = await session.scalars(text(SQL), params)
        ids = list(result)
        elapsed = (time.perf_counter() - started) * 1000

    return ids, elapsed


async def main_async(args: argparse.Namespace) -> int:
    settings = get_settings()
    engine = get_engine()
    strategy = settings.chunk_strategy

    try:
        async with get_session_factory()() as session:
            rows = (
                await session.execute(
                    select(Chunk.id, Chunk.embedding).where(
                        Chunk.embedding.is_not(None),
                        Chunk.strategy == strategy,
                    )
                )
            ).all()

            await session.commit()

            if len(rows) < args.k * 2:
                print(f"Too few indexed chunks: {len(rows)}. At least twice k is required.")
                return 1

            picks = random.Random(args.seed).sample(rows, min(args.queries, len(rows)))
            queries = [str([float(value) for value in vector]) for _, vector in picks]

            exact = []
            exact_times = []

            print(f"Running exact search for {len(queries)} queries...")

            for query in queries:
                ids, elapsed = await timed(
                    session,
                    [
                        "SET LOCAL enable_indexscan = off",
                        "SET LOCAL enable_bitmapscan = off",
                    ],
                    {"q": query, "k": args.k, "strategy": strategy},
                )
                exact.append(set(ids))
                exact_times.append(elapsed)

            results = []

            for ef in args.ef:
                recalls = []
                times = []

                print(f"Running HNSW with ef_search={ef}...")

                for query, truth in zip(queries, exact, strict=True):
                    ids, elapsed = await timed(
                        session,
                        [f"SET LOCAL hnsw.ef_search = {ef}"],
                        {"q": query, "k": args.k, "strategy": strategy},
                    )

                    recalls.append(len(truth & set(ids)) / args.k)
                    times.append(elapsed)

                results.append(
                    (
                        ef,
                        statistics.mean(recalls),
                        p95(times),
                        statistics.median(times),
                    )
                )

            async with session.begin():
                await session.execute(text(f"SET LOCAL hnsw.ef_search = {args.ef[0]}"))
                plan_result = await session.execute(
                    text("EXPLAIN ANALYZE " + SQL),
                    {
                        "q": queries[0],
                        "k": args.k,
                        "strategy": strategy,
                    },
                )
                plan_text = "\n".join(str(row[0]) for row in plan_result.fetchall())
                plan_text = re.sub(
                    r"'\[[^\]]*\]'",
                    "'[...]'",
                    plan_text,
                )

    finally:
        await engine.dispose()

    lines = [
        f"{len(rows):,} vectors, {len(queries)} queries, k = {args.k}.",
        "",
        f"| Search | recall@{args.k} | p95 ms | median ms |",
        "|---|---:|---:|---:|",
        (
            f"| Exact (no index) | 100% | "
            f"{p95(exact_times):.1f} | "
            f"{statistics.median(exact_times):.1f} |"
        ),
    ]

    for ef, recall, slow, middle in results:
        lines.append(f"| HNSW, ef_search = {ef} | {recall:.0%} | {slow:.1f} | {middle:.1f} |")

    lines += [
        "",
        f"EXPLAIN ANALYZE (ef_search = {args.ef[0]}):",
        "",
        "```",
        plan_text,
        "```",
    ]

    block = "\n".join(lines)
    print("\n" + block)

    if "hnsw" not in plan_text.lower():
        print(
            "\nNote: The plan does not use the HNSW index. "
            "With a small table, PostgreSQL may prefer a full scan."
        )

    notes = Path(args.notes)
    old = notes.read_text(encoding="utf-8") if notes.exists() else "# Notes\n"

    has_start = START in old
    has_end = END in old

    if has_start != has_end:
        print("\nERROR: NOTES.md contains only one index marker. No notes were changed.")
        return 1

    body = f"{START}\n{block}\n{END}"

    if has_start:
        new = old[: old.index(START)] + body + old[old.index(END) + len(END) :]
    else:
        new = old.rstrip("\n") + "\n\n## D13 - The index: recall against speed\n\n" + body + "\n"

    if notes.exists():
        backup = notes.with_name("NOTES.md.day13-step5.bak")
        if backup.exists():
            print(f"\nERROR: Backup already exists: {backup}")
            print("No notes were changed.")
            return 1
        backup.write_text(old, encoding="utf-8")
        print(f"\nBackup created: {backup}")

    notes.write_text(new, encoding="utf-8")
    print(f"\nResults written to {notes}.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--ef", type=int, nargs="+", default=[10, 40, 100])
    parser.add_argument("--queries", type=int, default=50)
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--seed", type=int, default=13)
    parser.add_argument("--notes", default="NOTES.md")

    args = parser.parse_args()

    if args.queries <= 0 or args.k <= 0:
        parser.error("--queries and --k must be positive")

    if not args.ef or any(value <= 0 for value in args.ef):
        parser.error("All --ef values must be positive")

    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
