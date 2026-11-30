"""Split parsed document pages into searchable chunks."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

CHARS = 4
PARENT_TOKENS = 1200
MIN_TOKENS = 40

BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")


Pages = list[tuple[int, str, list[str]]]


def tokens(text: str) -> int:
    """Estimate token count using approximately four characters per token."""
    return max(1, (len(text) + CHARS - 1) // CHARS)


def heading_title(line: str) -> str | None:
    """Return a Markdown heading title, if present."""
    match = HEADING.match(line.strip())
    return match.group(2).strip() if match else None


@dataclass
class Block:
    """A meaningful text block from a document."""

    kind: str
    text: str
    page_no: int
    headings: list[str] = field(default_factory=list)
    page_end: int | None = None

    def __post_init__(self) -> None:
        if self.page_end is None:
            self.page_end = self.page_no


@dataclass
class Piece:
    """A parent or child chunk ready for storage."""

    ordinal: int
    kind: str
    text: str
    page_no: int
    page_end: int
    headings: list[str]
    parent: int | None = None

    @property
    def tokens(self) -> int:
        return tokens(self.text)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def heading_marks(text: str) -> list[tuple[int, list[str]]]:
    """Find heading positions and their hierarchical paths."""
    events: list[tuple[int, list[str]]] = []
    stack: list[tuple[int, str]] = []
    offset = 0
    in_code = False
    fence = None

    for line in text.splitlines(keepends=True):
        stripped = line.strip()

        if FENCE.match(line):
            marker = stripped[:3]
            if not in_code:
                in_code = True
                fence = marker
            elif marker == fence:
                in_code = False
                fence = None
            offset += len(line)
            continue

        if not in_code:
            match = HEADING.match(stripped)
            if match:
                level = len(match.group(1))
                title = match.group(2).strip()

                while stack and stack[-1][0] >= level:
                    stack.pop()

                stack.append((level, title))
                events.append((offset, [item[1] for item in stack]))

        offset += len(line)

    return events


def _headings_at(
    position: int,
    marks: list[tuple[int, list[str]]],
    fallback: list[str],
) -> list[str]:
    """Return the heading path active at a character position."""
    result = fallback

    for mark_position, path in marks:
        if mark_position > position:
            break
        result = path

    return list(result)


def chunk_fixed(
    pages: Pages,
    max_tokens: int = 400,
    overlap: int = 60,
) -> list[Piece]:
    """Split pages into fixed-size overlapping chunks without splitting words."""
    result: list[Piece] = []
    size = max(1, max_tokens * CHARS)
    overlap_chars = min(max(0, overlap * CHARS), size - 1)
    step = size - overlap_chars

    for page_no, text, page_headings in pages:
        marks = heading_marks(text)
        start = 0
        has_spaces = any(char.isspace() for char in text)

        while start < len(text):
            target = min(start + size, len(text))
            end = target

            if has_spaces and target < len(text):
                boundary = text.rfind(" ", start + 1, target + 1)
                if boundary > start:
                    end = boundary
                else:
                    boundary = text.find(" ", target)
                    if boundary >= 0:
                        end = boundary

            content = text[start:end].strip()

            if content:
                result.append(
                    Piece(
                        ordinal=len(result),
                        kind="text",
                        text=content,
                        page_no=page_no,
                        page_end=page_no,
                        headings=_headings_at(start, marks, page_headings),
                    )
                )

            if end >= len(text):
                break

            desired_start = start + step

            if has_spaces:
                boundary = text.rfind(" ", start + 1, desired_start + 1)
                start = boundary + 1 if boundary > start else desired_start
            else:
                start = desired_start

    return result


def split_blocks(text: str) -> list[tuple[str, str]]:
    """Split text into paragraphs, lists, tables and code blocks."""
    blocks: list[tuple[str, str]] = []
    current: list[str] = []
    current_kind = "text"
    in_code = False
    fence = None

    def flush() -> None:
        nonlocal current

        content = "\n".join(current).strip()
        if content:
            blocks.append((current_kind, content))

        current = []

    for line in text.splitlines():
        stripped = line.strip()

        if FENCE.match(line):
            if not in_code:
                flush()
                current_kind = "code"
                in_code = True
                fence = stripped[:3]

            current.append(line)

            if in_code and stripped.startswith(fence) and len(current) > 1:
                in_code = False
                flush()
                current_kind = "text"
                fence = None

            continue

        if in_code:
            current.append(line)
            continue

        if not stripped:
            flush()
            current_kind = "text"
            continue

        if stripped.startswith("|"):
            if current and current_kind != "table":
                flush()

            current_kind = "table"
            current.append(line)
            continue

        if BULLET.match(line):
            if current and current_kind != "list":
                flush()

            current_kind = "list"
            current.append(line)
            continue

        if HEADING.match(stripped):
            flush()
            blocks.append(("heading", stripped))
            current_kind = "text"
            continue

        if current_kind in ("list", "table"):
            flush()
            current_kind = "text"

        current.append(line)

    flush()
    return blocks


def to_blocks(pages: Pages) -> list[Block]:
    """Convert pages into blocks while maintaining heading hierarchy."""
    result: list[Block] = []

    for page_no, text, page_headings in pages:
        marks = heading_marks(text)
        active = list(page_headings)
        offset = 0

        for kind, content in split_blocks(text):
            position = text.find(content, offset)

            if position < 0:
                position = offset

            active = _headings_at(position, marks, active)

            if kind == "heading":
                title = heading_title(content)
                match = HEADING.match(content)

                if title and match:
                    level = len(match.group(1))

                    if marks:
                        active = _headings_at(position, marks, active)
                    else:
                        active = [*page_headings[: max(0, level - 1)], title]

                offset = position + len(content)
                continue

            result.append(
                Block(
                    kind=kind,
                    text=content,
                    page_no=page_no,
                    headings=list(active),
                    page_end=page_no,
                )
            )
            offset = position + len(content)

    return result


def split_rows(block: Block, max_tokens: int) -> list[Block]:
    """Split long lists and tables at row boundaries."""
    result: list[Block] = []
    current: list[str] = []

    for row in block.text.splitlines():
        candidate = "\n".join([*current, row])

        if current and tokens(candidate) > max_tokens:
            result.append(
                Block(
                    block.kind,
                    "\n".join(current),
                    block.page_no,
                    list(block.headings),
                    block.page_end,
                )
            )
            current = [row]
        else:
            current.append(row)

    if current:
        result.append(
            Block(
                block.kind,
                "\n".join(current),
                block.page_no,
                list(block.headings),
                block.page_end,
            )
        )

    return result


def split_long(block: Block, max_tokens: int) -> list[Block]:
    """Split oversized paragraphs or code blocks into smaller pieces."""
    if block.kind in ("list", "table"):
        return split_rows(block, max_tokens)

    result: list[Block] = []
    current: list[str] = []

    def append_piece(content: str) -> None:
        if content.strip():
            result.append(
                Block(
                    block.kind,
                    content.strip(),
                    block.page_no,
                    list(block.headings),
                    block.page_end,
                )
            )

    for sentence in SENTENCE_END.split(block.text):
        candidate = " ".join([*current, sentence])

        if current and tokens(candidate) > max_tokens:
            append_piece(" ".join(current))
            current = [sentence]
        else:
            current.append(sentence)

    if current:
        content = " ".join(current)

        if tokens(content) <= max_tokens:
            append_piece(content)
        else:
            words = content.split()
            part: list[str] = []

            for word in words:
                candidate = " ".join([*part, word])

                if part and tokens(candidate) > max_tokens:
                    append_piece(" ".join(part))
                    part = [word]
                else:
                    part.append(word)

            if part:
                append_piece(" ".join(part))

    return result


def section_units(blocks: list[Block], max_tokens: int) -> list[Block]:
    """Split oversized blocks while preserving their structure."""
    result: list[Block] = []

    for block in blocks:
        if tokens(block.text) <= max_tokens:
            result.append(block)
        else:
            result.extend(split_long(block, max_tokens))

    return result


def merge_tiny(
    blocks: list[Block],
    minimum: int = MIN_TOKENS,
    max_tokens: int = 400,
) -> list[Block]:
    """Merge tiny neighbouring blocks when their structure matches."""
    result: list[Block] = []

    for block in blocks:
        if (
            result
            and tokens(block.text) < minimum
            and result[-1].headings == block.headings
            and result[-1].kind == block.kind
            and tokens(result[-1].text + "\n" + block.text) <= max_tokens
        ):
            previous = result[-1]
            result[-1] = Block(
                kind=previous.kind,
                text=previous.text + "\n" + block.text,
                page_no=previous.page_no,
                headings=list(previous.headings),
                page_end=block.page_end,
            )
        else:
            result.append(block)

    return result


def pack_blocks(blocks: list[Block], max_tokens: int) -> list[Block]:
    """Pack adjacent compatible blocks without exceeding the size limit."""
    packed: list[Block] = []
    current: Block | None = None

    for block in blocks:
        if current is None:
            current = block
            continue

        combined = current.text + "\n\n" + block.text

        compatible = (
            current.headings == block.headings
            and current.kind == block.kind
            and tokens(combined) <= max_tokens
        )

        if compatible:
            current = Block(
                kind=current.kind,
                text=combined,
                page_no=current.page_no,
                headings=list(current.headings),
                page_end=block.page_end,
            )
        else:
            packed.append(current)
            current = block

    if current is not None:
        packed.append(current)

    return packed


def chunk_structure(
    pages: Pages,
    max_tokens: int = 400,
) -> list[Piece]:
    """Create parent chunks and searchable child chunks."""
    if max_tokens < 1:
        raise ValueError("max_tokens must be at least 1")

    blocks = to_blocks(pages)
    blocks = section_units(blocks, max_tokens)
    blocks = merge_tiny(blocks, MIN_TOKENS, max_tokens)
    blocks = pack_blocks(blocks, max_tokens)

    children: list[Piece] = []

    for block in blocks:
        content = block.text.strip()

        if not content:
            continue

        children.append(
            Piece(
                ordinal=len(children),
                kind=block.kind,
                text=content,
                page_no=block.page_no,
                page_end=block.page_end or block.page_no,
                headings=list(block.headings),
            )
        )

    result: list[Piece] = []
    parent_children: list[Piece] = []
    parent_tokens = 0
    parent_key: tuple[str, ...] | None = None

    def flush_parent() -> None:
        nonlocal parent_children, parent_tokens, parent_key

        if not parent_children:
            return

        parent_ordinal = len(result)
        parent_text = "\n\n".join(child.text for child in parent_children)

        result.append(
            Piece(
                ordinal=parent_ordinal,
                kind="parent",
                text=parent_text,
                page_no=parent_children[0].page_no,
                page_end=parent_children[-1].page_end,
                headings=list(parent_children[0].headings),
            )
        )

        for child in parent_children:
            result.append(
                Piece(
                    ordinal=len(result),
                    kind=child.kind,
                    text=child.text,
                    page_no=child.page_no,
                    page_end=child.page_end,
                    headings=list(child.headings),
                    parent=parent_ordinal,
                )
            )

        parent_children = []
        parent_tokens = 0
        parent_key = None

    for child in children:
        key = tuple(child.headings)
        child_tokens = child.tokens

        if parent_children and (parent_key != key or parent_tokens + child_tokens > PARENT_TOKENS):
            flush_parent()

        if not parent_children:
            parent_key = key

        parent_children.append(child)
        parent_tokens += child_tokens

    flush_parent()
    return result


STRATEGIES = {
    "fixed": chunk_fixed,
    "structure": chunk_structure,
}


def chunk_pages(
    pages: Pages,
    strategy: str = "structure",
    max_tokens: int = 400,
    overlap: int = 60,
) -> list[Piece]:
    """Chunk parsed pages using the selected strategy."""
    if strategy == "fixed":
        return chunk_fixed(pages, max_tokens=max_tokens, overlap=overlap)

    if strategy == "structure":
        return chunk_structure(pages, max_tokens=max_tokens)

    raise ValueError(f"Unknown chunk strategy: {strategy}. Choose one of: {', '.join(STRATEGIES)}")
