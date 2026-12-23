"""Ask your product every question in eval/retrieval_set.jsonl and write EVAL_v0.md.

    uv run python scripts/eval_v0.py
    uv run python scripts/eval_v0.py --url https://your-app.onrender.com

Two columns are checked by the script: did the answer cite an expected
document, and was the unanswerable question refused? The last column,
Right?, is yours: read every answer.
"""

import argparse
import sys
import time
from pathlib import Path

import httpx

from kuralgpt.retrieval.evalset import load_cases, matches


def cell(text: str, size: int = 160) -> str:
    text = " ".join(str(text).split()).replace("|", "/")
    return text[:size] + ("…" if len(text) > size else "")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--set", default="eval/retrieval_set.jsonl")
    parser.add_argument("--out", default="EVAL_v0.md")
    args = parser.parse_args()

    cases = load_cases(Path(args.set))
    rows, cited_ok, refused_ok, seconds = [], 0, 0, []

    with httpx.Client(base_url=args.url.rstrip("/"), timeout=90) as client:
        for number, case in enumerate(cases, start=1):
            started = time.perf_counter()
            try:
                r = client.post("/v1/ask", json={"question": case.q, "stream": False})
            except httpx.HTTPError as error:
                print(f"Q{number}: Request failed: {error}", file=sys.stderr)
                return 1

            seconds.append(time.perf_counter() - started)

            if r.status_code != 200:
                print(
                    f"Q{number}: HTTP {r.status_code} {r.text[:200]}",
                    file=sys.stderr,
                )
                return 1

            body = r.json()
            places = [
                {
                    "document": c["document"],
                    "url": c["url"],
                    "path": c["url"],
                    "page_no": c["page"],
                    "page_end": c["page"],
                }
                for c in body["citations"]
            ]

            if case.answerable:
                good = any(
                    matches({"doc": expected["doc"]}, place)
                    for expected in case.expect
                    for place in places
                )
                check = "yes" if good else ("refused" if body["refused"] else "no")
                cited_ok += good
            else:
                good = body["refused"]
                check = "refused ✓" if good else "ANSWERED ✗"
                refused_ok += good

            sources = "; ".join(
                f"{c['document']} p.{c['page']} ({c['url']})" for c in body["citations"]
            )
            answer = cell(body["answer"], 2000)
            sources = cell(sources, 1000) or "-"

            rows.append(f"| {number} | {cell(case.q, 80)} | {answer} | {sources} | {check} | ___ |")

            print(f"Q{number} {check:<10} {seconds[-1]:.1f}s  {case.q[:60]}")

    answerable = sum(case.answerable for case in cases)

    head = [
        "# EVAL v0: my questions, my product's answers",
        "",
        f"Asked {args.url} on {time.strftime('%Y-%m-%d %H:%M')}. "
        f"Cited an expected document: {cited_ok} of {answerable}. "
        f"Unanswerable refused: {refused_ok} of "
        f"{len(cases) - answerable}. "
        f"Slowest answer: {max(seconds):.1f} s."
        if seconds
        else "No evaluation questions were found.",
        "",
        "Right? is mine to fill: R = right and complete, P = partly, "
        "W = wrong, C = correct refusal.",
        "",
        "| # | Question | Answer | Sources | Expected source cited? | Right? |",
        "|---|---|---|---|---|---|",
        *rows,
    ]

    Path(args.out).write_text("\n".join(head) + "\n", encoding="utf-8")
    print(f"\nWritten to {args.out}. Now read every answer and fill the Right? column.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
