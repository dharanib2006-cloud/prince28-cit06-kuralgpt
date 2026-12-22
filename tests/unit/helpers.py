"""Small builders shared by the unit tests."""

from kuralgpt.retrieval.vector import Hit


def hit(n: int, text: str, **changes) -> Hit:
    base = {
        "chunk_id": n,
        "document_id": n,
        "document": f"Guide {n}",
        "url": f"https://x.test/guide-{n}",
        "page_no": n,
        "page_end": n,
        "headings": ["Guide", f"Part {n}"],
        "kind": "text",
        "text": text,
        "score": round(0.9 - n / 10, 2),
        "metadata": {"year": 2024},
    }
    return Hit(**(base | changes))
