"""Unit tests for document chunking."""

import pytest

from kuralgpt.ingest.chunk import (
    Block,
    chunk_fixed,
    chunk_pages,
    chunk_structure,
    heading_marks,
    heading_title,
    merge_tiny,
    pack_blocks,
    split_blocks,
    split_long,
    split_rows,
    to_blocks,
    tokens,
)


def test_tokens_estimates_four_characters_per_token():
    assert tokens("abcdefgh") == 2


def test_heading_title_extracts_markdown_heading():
    assert heading_title("## Introduction") == "Introduction"


def test_heading_title_returns_none_for_normal_text():
    assert heading_title("Normal paragraph") is None


def test_heading_marks_tracks_heading_hierarchy():
    marks = heading_marks("# Chapter\n## Section\n# Next")
    assert marks == [
        (0, ["Chapter"]),
        (10, ["Chapter", "Section"]),
        (21, ["Next"]),
    ]


def test_split_blocks_identifies_paragraphs():
    blocks = split_blocks("First paragraph.\n\nSecond paragraph.")
    assert len(blocks) == 2
    assert all(kind == "text" for kind, _ in blocks)


def test_split_blocks_identifies_lists_and_tables():
    blocks = split_blocks("- One\n- Two\n\n| A | B |\n|---|---|")
    assert [kind for kind, _ in blocks] == ["list", "table"]


def test_split_blocks_identifies_code_blocks():
    blocks = split_blocks("```python\nprint('hello')\n```")
    assert len(blocks) == 1
    assert blocks[0][0] == "code"


def test_to_blocks_preserves_page_and_headings():
    blocks = to_blocks([(3, "Some content", ["Chapter", "Section"])])
    assert len(blocks) == 1
    assert blocks[0].page_no == 3
    assert blocks[0].headings == ["Chapter", "Section"]


def test_split_rows_keeps_table_rows_together():
    block = Block("table", "| A |\n| B |\n| C |", 1)
    pieces = split_rows(block, max_tokens=2)
    assert len(pieces) > 1
    assert all(piece.kind == "table" for piece in pieces)


def test_split_long_respects_token_limit():
    block = Block("text", " ".join(["word"] * 100), 1)
    pieces = split_long(block, max_tokens=10)
    assert len(pieces) > 1
    assert all(tokens(piece.text) <= 10 for piece in pieces)


def test_merge_tiny_combines_compatible_blocks():
    blocks = [
        Block("text", "Small one", 1, ["Section"]),
        Block("text", "Small two", 1, ["Section"]),
    ]
    merged = merge_tiny(blocks, minimum=40, max_tokens=100)
    assert len(merged) == 1
    assert "Small one" in merged[0].text
    assert "Small two" in merged[0].text


def test_pack_blocks_combines_compatible_blocks():
    blocks = [
        Block("text", "First paragraph", 1, ["Section"]),
        Block("text", "Second paragraph", 2, ["Section"]),
    ]
    packed = pack_blocks(blocks, max_tokens=100)
    assert len(packed) == 1
    assert packed[0].page_no == 1
    assert packed[0].page_end == 2


def test_fixed_chunking_applies_overlap():
    pages = [(1, "abcdefghij" * 20, [])]
    pieces = chunk_fixed(pages, max_tokens=10, overlap=2)
    assert len(pieces) > 1
    assert pieces[0].text[-8:] in pieces[1].text


def test_structure_chunking_creates_parent_and_child_pieces():
    pages = [(1, "This is a short section with useful content.", ["Chapter"])]
    pieces = chunk_structure(pages, max_tokens=100)

    parents = [piece for piece in pieces if piece.kind == "parent"]
    children = [piece for piece in pieces if piece.parent is not None]

    assert len(parents) == 1
    assert len(children) == 1
    assert children[0].parent == parents[0].ordinal


def test_structure_chunking_preserves_page_ranges_and_ordinals():
    pages = [
        (1, "First section content.", ["Chapter"]),
        (2, "More content in the same section.", ["Chapter"]),
    ]
    pieces = chunk_structure(pages, max_tokens=100)

    parents = [piece for piece in pieces if piece.kind == "parent"]

    assert parents
    assert parents[0].page_no == 1
    assert parents[0].page_end == 2
    assert [piece.ordinal for piece in pieces] == list(range(len(pieces)))


def test_chunk_pages_rejects_unknown_strategy():
    with pytest.raises(ValueError, match="Unknown chunk strategy"):
        chunk_pages([(1, "Some content", [])], strategy="unknown")
