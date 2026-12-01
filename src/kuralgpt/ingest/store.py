"""Database storage helpers for parsed documents."""

import hashlib
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from kuralgpt.config import get_settings
from kuralgpt.ingest.chunk import chunk_pages
from kuralgpt.ingest.parse import ParsedDoc, ParseError
from kuralgpt.models import Chunk, Document, Page, ParseFailure


def _file_sha256(path: Path) -> str:
    """Calculate the SHA-256 hash of a file."""
    if not path.is_file():
        return hashlib.sha256(b"").hexdigest()

    sha256 = hashlib.sha256()

    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            sha256.update(chunk)

    return sha256.hexdigest()


def _store_chunks(session: Session, document: Document, parsed: ParsedDoc) -> None:
    """Generate and save parent and child chunks for a document."""
    settings = get_settings()

    pages = [(page.page_no, page.text, page.headings) for page in parsed.pages]

    pieces = chunk_pages(
        pages,
        strategy=settings.chunk_strategy,
        max_tokens=settings.chunk_tokens,
        overlap=settings.chunk_overlap,
    )

    parent_ids: dict[int, int] = {}

    for piece in pieces:
        parent_id = None

        if piece.parent is not None:
            parent_id = parent_ids.get(piece.parent)

            if parent_id is None:
                raise ValueError(
                    f"Parent chunk ordinal {piece.parent} was not saved "
                    f"before child chunk {piece.ordinal}"
                )

        chunk = Chunk(
            document_id=document.id,
            parent_id=parent_id,
            strategy=settings.chunk_strategy,
            ordinal=piece.ordinal,
            kind=piece.kind,
            page_no=piece.page_no,
            page_end=piece.page_end,
            headings=piece.headings,
            metadata_={},
            tokens=piece.tokens,
            sha256=piece.sha256,
            text=piece.text,
        )

        session.add(chunk)
        session.flush()

        if piece.kind == "parent":
            parent_ids[piece.ordinal] = chunk.id


def store_parsed_document(
    session: Session,
    path: Path,
    parsed: ParsedDoc,
    source_url: str | None = None,
) -> Document:
    """Save a parsed document, its pages, and its chunks."""
    path = Path(path)
    file_hash = _file_sha256(path)
    external_id = f"raw:{hashlib.sha256(path.resolve().as_posix().encode('utf-8')).hexdigest()}"

    document = session.scalar(select(Document).where(Document.external_id == external_id))

    metadata = {
        "path": str(path),
        "parser": parsed.parser,
        "pages": len(parsed.pages),
        "tables": sum(len(page.tables) for page in parsed.pages),
        "scanned_pages": parsed.scanned_pages,
    }

    if document is None:
        document = Document(
            external_id=external_id,
            title=parsed.title,
            source_url=source_url,
            doc_type=parsed.kind,
            sha256=file_hash,
            metadata_=metadata,
        )
        session.add(document)
        session.flush()
    else:
        document.title = parsed.title
        document.source_url = source_url
        document.doc_type = parsed.kind
        document.sha256 = file_hash
        document.metadata_ = metadata

        session.query(Chunk).filter(Chunk.document_id == document.id).delete(
            synchronize_session=False
        )

        session.query(Page).filter(Page.document_id == document.id).delete(
            synchronize_session=False
        )

        session.flush()

    for parsed_page in parsed.pages:
        session.add(
            Page(
                document_id=document.id,
                page_no=parsed_page.page_no,
                text=parsed_page.text,
                headings=parsed_page.headings,
            )
        )

    session.flush()

    _store_chunks(session, document, parsed)

    # A successful retry clears the previous failure.
    failure = session.scalar(select(ParseFailure).where(ParseFailure.path == str(path)))

    if failure is not None:
        session.delete(failure)

    session.flush()
    return document


def record_parse_failure(
    session: Session,
    path: Path,
    error: ParseError,
    source_url: str | None = None,
) -> ParseFailure:
    """Record a parsing failure or increment its retry count."""
    path = Path(path)
    path_string = str(path)
    file_hash = _file_sha256(path)

    failure = session.scalar(select(ParseFailure).where(ParseFailure.path == path_string))

    if failure is None:
        failure = ParseFailure(
            path=path_string,
            sha256=file_hash,
            source_url=source_url,
            reason=error.reason,
            detail=error.detail,
            attempts=1,
        )
        session.add(failure)
    else:
        failure.sha256 = file_hash
        failure.source_url = source_url
        failure.reason = error.reason
        failure.detail = error.detail
        failure.attempts += 1

    session.flush()
    return failure
