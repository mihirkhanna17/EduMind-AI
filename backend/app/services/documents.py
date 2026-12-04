"""Extract, index, and retrieve study material with page or slide provenance."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import PurePosixPath

import pymupdf
from office_oxide import Document as OfficeDocument
from office_oxide import OfficeOxideError, ParseOptions
from pptx import Presentation
from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.models import Document, DocumentChunk

CHUNK_SIZE = 1200
CHUNK_OVERLAP = 150
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_FILE_TEXT = 500_000
MATERIAL_FORMATS = ("pdf", "ppt", "pptx")


@dataclass(frozen=True)
class SourceExcerpt:
    chunk_id: int
    document_id: int
    filename: str
    source_type: str
    location: int | None
    content: str

    @property
    def label(self) -> str:
        if self.location is None:
            return self.filename
        unit = "page" if self.source_type == "pdf" else "slide"
        return f"{self.filename}, {unit} {self.location}"


def _office_text(value: object) -> str:
    if isinstance(value, list):
        return "\n".join(filter(None, (_office_text(item) for item in value)))
    if not isinstance(value, dict):
        return ""
    if value.get("type") == "text":
        return str(value.get("text") or "")
    if value.get("type") == "line_break":
        return "\n"
    if "content" in value:
        content = value["content"]
        if isinstance(content, list):
            return "".join(_office_text(item) for item in content)
        return _office_text(content)
    return "\n".join(
        filter(None, (_office_text(item) for item in value.values() if isinstance(item, (dict, list))))
    )


def extract_material(filename: str, data: bytes) -> tuple[str, list[str]]:
    source_type = PurePosixPath(filename).suffix.lower().lstrip(".")
    if source_type not in MATERIAL_FORMATS:
        raise ValueError("Choose a PDF, PPT, or PPTX file.")
    try:
        if source_type == "pdf":
            with pymupdf.open(stream=data, filetype="pdf") as pdf:
                if pdf.needs_pass:
                    raise ValueError("Remove the PDF password before uploading.")
                sections = [page.get_text(sort=True) for page in pdf]
        else:
            options = ParseOptions(strict=True, text_chars=MAX_FILE_TEXT)
            with OfficeDocument.from_bytes(data, source_type, options=options) as deck:
                sections = [
                    _office_text(section["elements"]) + "\n" + _office_text(section.get("speaker_notes", []))
                    for section in deck.to_ir()["sections"]
                ]
    except (pymupdf.FileDataError, OfficeOxideError) as exc:
        raise ValueError("This file could not be read. Check that it opens and try exporting a new copy.") from exc

    if not sections:
        raise ValueError("This file has no pages or slides to open.")
    if sum(map(len, sections)) > MAX_FILE_TEXT:
        raise ValueError("This file contains too much text. Split it into smaller files and try again.")
    return source_type, [section.replace("\x00", "") for section in sections]


def _section_chunks(sections: list[str]) -> list[tuple[int, str]]:
    return [
        (location, chunk)
        for location, section in enumerate(sections, start=1)
        for chunk in chunk_text(section)
    ]


def material_chunks(filename: str, data: bytes) -> tuple[str, list[tuple[int, str]]]:
    source_type, sections = extract_material(filename, data)
    return source_type, _section_chunks(sections)


def _legacy_chunks(source_type: str, data: bytes) -> list[str]:
    if source_type == "pdf":
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            sections = [page.get_text() for page in pdf]
    elif source_type == "pptx":
        deck = Presentation(BytesIO(data))
        sections = [
            "\n".join(shape.text_frame.text for shape in slide.shapes
                      if shape.has_text_frame and shape.text_frame.text.strip())
            for slide in deck.slides
        ]
    else:
        return []
    whole_text = "\n\n".join(sections)
    return [
        chunk for start in range(0, len(whole_text), CHUNK_SIZE - CHUNK_OVERLAP)
        if (chunk := whole_text[start:start + CHUNK_SIZE].strip())
    ]


def chunk_text(full_text: str) -> list[str]:
    chunks = []
    step = CHUNK_SIZE - CHUNK_OVERLAP
    for start in range(0, len(full_text), step):
        end = start + CHUNK_SIZE
        chunk = full_text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(full_text):
            break
    return chunks


async def ingest_document(
    db: AsyncSession, user_id: int, filename: str, data: bytes, *, subject: str | None = None,
) -> Document:
    filename = PurePosixPath(filename.replace("\\", "/").replace("\x00", "")).name[:512]
    content_hash = sha256(data).hexdigest()
    existing_query = select(Document).where(
        Document.user_id == user_id, Document.subject == subject, Document.content_hash == content_hash
    )
    if subject:
        existing = await db.scalar(existing_query)
        if existing:
            if existing.page_count is None:
                await attach_original(db, existing, data)
            return existing

    source_type, sections = await run_in_threadpool(extract_material, filename, data)
    chunks = _section_chunks(sections)
    statement = (
        insert(Document)
        .values(
            user_id=user_id, filename=filename, source_type=source_type, subject=subject,
            content_hash=content_hash, original_data=data, page_count=len(sections),
        )
        .on_conflict_do_nothing(constraint="uq_document_upload")
        .returning(Document)
    )
    document = await db.scalar(statement)
    if document is None:
        return (await db.scalars(existing_query)).one()

    db.add_all(DocumentChunk(document_id=document.id, location=location, content=chunk) for location, chunk in chunks)
    await db.commit()
    return document


async def attach_original(db: AsyncSession, document: Document, data: bytes) -> None:
    fingerprint = sha256(data).hexdigest()
    if document.content_hash and fingerprint != document.content_hash:
        raise ValueError("Choose the exact file originally uploaded for this citation.")
    _, sections = await run_in_threadpool(extract_material, document.filename, data)
    if not document.content_hash:
        saved = (await db.execute(
            select(DocumentChunk.location, DocumentChunk.content)
            .where(DocumentChunk.document_id == document.id).order_by(DocumentChunk.id)
        )).all()
        chunks = _section_chunks(sections)
        matches_pages = list(saved) == chunks
        matches_text = False
        if all(location is None for location, _ in saved):
            historical = await run_in_threadpool(_legacy_chunks, document.source_type, data)
            matches_text = [content for _, content in saved] == historical
        if not saved or not (matches_pages or matches_text):
            raise ValueError("This file does not match the text saved for this citation.")
    await db.execute(
        update(Document).where(Document.id == document.id, Document.original_data.is_(None))
        .values(original_data=data, page_count=len(sections))
    )
    await db.commit()


async def search_sources(
    db: AsyncSession,
    user_id: int,
    query: str,
    limit: int = 8,
    *,
    subject: str | None = None,
    concept_id: int | None = None,
) -> list[SourceExcerpt]:
    """Prefer excerpts linked by the roadmap, then exact lexeme matches in the subject."""
    rows = await db.execute(
        text("""
            WITH matches AS (
                SELECT dc.id AS chunk_id, d.id AS document_id, d.filename, d.source_type,
                       dc.location, dc.content, cm.chunk_id IS NOT NULL AS linked,
                       ts_rank(to_tsvector('english', dc.content), q.terms) AS rank
                FROM document_chunks dc
                JOIN documents d ON d.id = dc.document_id
                LEFT JOIN concept_materials cm ON cm.chunk_id = dc.id AND cm.concept_id = :concept_id
                CROSS JOIN (SELECT plainto_tsquery('english', :query) AS terms) q
                WHERE d.user_id = :user_id
                  AND (CAST(:subject AS text) IS NULL OR d.subject = :subject)
                  AND (cm.chunk_id IS NOT NULL OR to_tsvector('english', dc.content) @@ q.terms)
            ), ranked AS (
                SELECT *, row_number() OVER (
                    PARTITION BY document_id ORDER BY linked DESC, rank DESC, chunk_id
                ) AS within_document
                FROM matches
            )
            SELECT chunk_id, document_id, filename, source_type, location, content FROM ranked
            ORDER BY linked DESC, within_document, rank DESC, chunk_id
            LIMIT :limit
        """),
        {"user_id": user_id, "query": query, "limit": limit, "subject": subject, "concept_id": concept_id},
    )
    return [SourceExcerpt(**row) for row in rows.mappings()]


async def search_chunks(db: AsyncSession, user_id: int, query: str, limit: int = 4) -> list[str]:
    return [source.content for source in await search_sources(db, user_id, query, limit)]
