"""Load retrieval evaluation cases and measure whether expected results are found."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class Case:
    q: str
    expect: list[dict[str, Any]]

    @property
    def answerable(self) -> bool:
        return bool(self.expect)


def load_cases(path: str | Path) -> list[Case]:
    """Read retrieval cases from JSONL, ignoring blank and TODO placeholder lines."""
    cases = []

    with Path(path).open(encoding="utf-8-sig") as file:
        for line_number, line in enumerate(file, start=1):
            line = line.strip()
            if not line:
                continue

            try:
                item = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON on line {line_number}") from error

            question = item.get("q", "").strip()
            if question.startswith("TODO:"):
                continue

            cases.append(Case(question, item.get("expect", [])))

    return cases


def _normalise(value: str) -> str:
    """Make document names and URL paths comparable."""
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _values(value: Any) -> list[Any]:
    """Treat scalar metadata and list metadata consistently."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _same_number(expected: Any, actual: Any) -> bool:
    """Compare numeric identifiers even when one side is stored as text."""
    try:
        return int(expected) == int(actual)
    except (TypeError, ValueError):
        return str(expected).strip() == str(actual).strip()


def matches(expected: dict[str, Any], row: dict[str, Any]) -> bool:
    """Match the expected document and its structured metadata."""
    document = expected.get("doc")
    if not document:
        return False

    filename = str(document).replace("\\", "/").rsplit("/", 1)[-1]
    stem = filename.rsplit(".", 1)[0]
    wanted = _normalise(stem)

    candidates = [
        str(row.get("document", "")),
        str(row.get("url", "")),
        str(row.get("path", "")),
    ]

    document_match = any(wanted in _normalise(candidate) for candidate in candidates)

    if not document_match:
        return False

    kural_no = expected.get("kural_no")
    if kural_no is not None:
        actual_numbers = _values(row.get("kural_no"))
        if not any(_same_number(kural_no, value) for value in actual_numbers):
            return False

    adhikaram = expected.get("adhikaram")
    if adhikaram is not None:
        actual_names = _values(row.get("adhikaram"))
        wanted_name = str(adhikaram).strip().casefold()
        if not any(str(value).strip().casefold() == wanted_name for value in actual_names):
            return False

    page = expected.get("page")
    if page is not None:
        page_start = row.get("page_no")
        page_end = row.get("page_end", page_start)
        if page_start is None or page_end is None or not page_start <= page <= page_end:
            return False

    return True


def first_hit(case: Case, rows: list[dict[str, Any]]) -> int | None:
    """Return the one-based rank of the first result matching any expected item."""
    for rank, row in enumerate(rows, start=1):
        if any(matches(expected, row) for expected in case.expect):
            return rank

    return None


def summarise(ranks: list[int | None], k: int = 5) -> dict[str, float]:
    """Calculate hit rate at k and mean reciprocal rank."""
    if not ranks:
        return {"hit": 0.0, "mrr": 0.0}

    hits = sum(rank is not None and rank <= k for rank in ranks)
    reciprocal_ranks = [1 / rank if rank is not None else 0.0 for rank in ranks]

    return {
        "hit": hits / len(ranks),
        "mrr": round(sum(reciprocal_ranks) / len(ranks), 3),
    }
