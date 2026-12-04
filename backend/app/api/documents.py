from __future__ import annotations

import logging
from base64 import b64encode
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from google.genai import errors as model_errors
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_reader_user
from app.db import get_db
from app.models import Document, DocumentChunk, User
from app.services.documents import MATERIAL_FORMATS, MAX_FILE_BYTES, attach_original, ingest_document, search_chunks
from app.services.material_roadmap import MaterialRoadmapError, apply_material_roadmap
from app.services.material_reader import answer_material_question, load_material_page, reader_page_count

router = APIRouter(prefix="/documents", tags=["documents"])
logger = logging.getLogger(__name__)
SubjectName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ReaderUser = Annotated[int, Depends(require_reader_user)]
ReaderDb = Annotated[AsyncSession, Depends(get_db)]


class RoadmapRequest(BaseModel):
    user_id: int
    subject: SubjectName
    document_id: int | None = None  # older clients submit one document
    document_ids: list[int] = Field(default_factory=list, max_length=10)


class ReaderTurn(BaseModel):
    role: Literal["user", "bot"]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)]


class ReaderQuestion(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500)] | None = None
    region: tuple[float, float, float, float] | None = None
    history: list[ReaderTurn] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_region(self):
        if self.region:
            x, y, width, height = self.region
            if not (0 <= x < 1 and 0 <= y < 1 and 0.001 <= width <= 1 - x + 1e-9
                    and 0.001 <= height <= 1 - y + 1e-9):
                raise ValueError("Select an area inside the page or slide.")
        return self


def _material_out(document: Document, has_indexed_text: bool) -> dict:
    return {
        "document_id": document.id,
        "filename": document.filename,
        "source_type": document.source_type,
        "subject": document.subject,
        "has_indexed_text": has_indexed_text,
    }


_has_indexed_text = select(DocumentChunk.id).where(DocumentChunk.document_id == Document.id).exists()


@router.get("")
async def list_material(user_id: int, subject: SubjectName, db: AsyncSession = Depends(get_db)):
    documents = await db.execute(
        select(Document, _has_indexed_text)
        .where(
            Document.user_id == user_id,
            or_(Document.subject == subject, Document.subject.is_(None)),
            Document.source_type.in_(MATERIAL_FORMATS),
            or_(Document.page_count.is_not(None), _has_indexed_text),
        )
        .order_by(Document.id.desc())
    )
    return {"documents": [_material_out(document, has_text) for document, has_text in documents]}


@router.post("/upload")
async def upload(
    user_id: int, file: UploadFile, subject: SubjectName | None = None, db: AsyncSession = Depends(get_db),
):
    data = await _read_upload(file)
    if await db.get(User, user_id) is None:
        raise HTTPException(404, "Learner not found.")
    try:
        document = await ingest_document(db, user_id, file.filename or "upload", data, subject=subject)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    has_text = await db.scalar(select(_has_indexed_text).select_from(Document).where(Document.id == document.id))
    return _material_out(document, bool(has_text))


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(413, "Upload files up to 20 MB each.")
    if not data:
        raise HTTPException(400, "This file is empty.")
    return data


async def _reader_document(db: AsyncSession, user_id: int, document_id: int) -> Document:
    document = await db.scalar(select(Document).where(
        Document.id == document_id, Document.user_id == user_id, Document.source_type.in_(MATERIAL_FORMATS),
    ))
    if document is None:
        raise HTTPException(404, "Study material not found.")
    return document


@router.get("/{document_id}/reader")
async def read_material(document_id: int, response: Response, user_id: ReaderUser, db: ReaderDb):
    document = await _reader_document(db, user_id, document_id)
    has_text = await db.scalar(select(_has_indexed_text).select_from(Document).where(Document.id == document.id))
    response.headers["Cache-Control"] = "private, no-store"
    return {
        **_material_out(document, bool(has_text)),
        "page_count": await reader_page_count(db, document),
        "has_original": document.page_count is not None,
    }


@router.post("/{document_id}/reader/original")
async def restore_original(document_id: int, file: UploadFile, user_id: ReaderUser, db: ReaderDb):
    document = await _reader_document(db, user_id, document_id)
    if document.page_count is None:
        try:
            await attach_original(db, document, await _read_upload(file))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    await db.refresh(document, attribute_names=["page_count"])
    return {"page_count": document.page_count, "has_original": document.page_count is not None}


@router.get("/{document_id}/reader/pages/{page_number}")
async def read_material_page(
    document_id: int, page_number: int, response: Response, user_id: ReaderUser, db: ReaderDb,
):
    document = await _reader_document(db, user_id, document_id)
    if not 1 <= page_number <= await reader_page_count(db, document):
        raise HTTPException(404, "Page or slide not found.")
    page = await load_material_page(db, document, page_number)
    response.headers["Cache-Control"] = "private, no-store"
    return {"text": page.text, "image": b64encode(page.image).decode("ascii") if page.image else None}


@router.post("/{document_id}/reader/pages/{page_number}/ask")
async def ask_material_page(
    document_id: int, page_number: int, req: ReaderQuestion, user_id: ReaderUser, db: ReaderDb,
):
    document = await _reader_document(db, user_id, document_id)
    if not 1 <= page_number <= await reader_page_count(db, document):
        raise HTTPException(404, "Page or slide not found.")
    page = await load_material_page(db, document, page_number)
    if req.region and not page.image:
        raise HTTPException(409, "Open the visual preview before asking about a selected area.")
    if not page.text and not page.image:
        raise HTTPException(409, "Attach the original file to ask about this page or slide.")
    if req.quote and " ".join(req.quote.split()) not in " ".join(page.text.split()):
        raise HTTPException(400, "Select text from the current page or slide.")
    try:
        answer = await answer_material_question(
            db, document, page_number, page, req.question, req.quote, req.region,
            [turn.model_dump() for turn in req.history],
        )
        if not answer:
            raise RuntimeError("Empty tutor response")
    except (model_errors.APIError, httpx.HTTPError, RuntimeError) as exc:
        logger.warning("Material tutor request failed (%s)", type(exc).__name__)
        raise HTTPException(503, "The tutor could not answer right now. Try sending your question again.") from exc
    return {"answer": answer}


@router.post("/roadmap")
async def generate_roadmap(req: RoadmapRequest, db: AsyncSession = Depends(get_db)):
    document_ids = set(req.document_ids)
    if req.document_id is not None:
        document_ids.add(req.document_id)
    try:
        topics, added = await apply_material_roadmap(db, req.user_id, req.subject, document_ids)
    except MaterialRoadmapError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    await db.commit()
    return {
        "topics": [{"id": concept.id, "name": concept.name} for concept in topics],
        "added_concepts": [{"id": concept.id, "name": concept.name} for concept in added],
        "skipped_existing": len(topics) - len(added),
    }


@router.get("/search")
async def search(user_id: int, q: str, db: AsyncSession = Depends(get_db)):
    return {"chunks": await search_chunks(db, user_id, q)}
