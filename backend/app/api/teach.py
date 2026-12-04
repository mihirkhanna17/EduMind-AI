from __future__ import annotations

import json
import logging
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import Concept, LessonBlock, Session
from app.services.teaching import generate_lesson_streaming, lesson_sources

router = APIRouter(prefix="/teach", tags=["teach"])
logger = logging.getLogger(__name__)


async def _learner_concept(db: AsyncSession, user_id: int, concept_id: int) -> Concept:
    concept = await db.get(Concept, concept_id)
    if concept is None or concept.user_id not in (None, user_id):
        raise HTTPException(404, "Topic not found.")
    return concept


@router.get("/lessons")
async def stored_lesson(user_id: int, concept_id: int, db: AsyncSession = Depends(get_db)):
    """Restore the latest complete generation when its source material is still current."""
    concept = await _learner_concept(db, user_id, concept_id)
    sources = await lesson_sources(db, user_id, concept)
    query = (
        select(LessonBlock)
        .join(Session, Session.id == LessonBlock.session_id)
        .where(
            Session.user_id == user_id,
            LessonBlock.concept_id == concept_id,
            LessonBlock.parent_block_id.is_(None),
        )
    )
    latest = await db.scalar(query.order_by(LessonBlock.id.desc()).limit(1))
    empty = {"blocks": [], "sources": [], "has_material": bool(sources)}
    if latest is None:
        return empty

    blocks = list((await db.scalars(
        query.where(LessonBlock.generation_id == latest.generation_id).order_by(LessonBlock.id)
    )).all())
    if latest.generation_id is None:
        # Older lessons used the intuition marker as the best available run boundary.
        start = max((i for i, block in enumerate(blocks) if block.type == "intuition"), default=0)
        blocks = blocks[start:]
    if (blocks[0].source_chunk_ids or []) != [source.chunk_id for source in sources]:
        return empty
    return {
        "blocks": [{"id": block.id, "type": block.type, "content": block.content} for block in blocks],
        "sources": [asdict(source) for source in sources],
        "has_material": bool(sources),
    }


@router.get("/stream")
async def stream_lesson(
    user_id: int,
    session_id: int,
    concept_id: int,
    reference: str | None = None,
    refresh: bool = False,
    db: AsyncSession = Depends(get_db),
):
    await _learner_concept(db, user_id, concept_id)
    session = await db.get(Session, session_id)
    if session is None or session.user_id != user_id:
        raise HTTPException(404, "Learning session not found.")

    async def event_source():
        try:
            async for event in generate_lesson_streaming(db, user_id, session_id, concept_id, reference, refresh=refresh):
                name = event.pop("event")
                yield f"event: {name}\ndata: {json.dumps(event)}\n\n"
        except Exception as exc:
            logger.warning("Lesson stream failed (%s)", type(exc).__name__)
            detail = json.dumps({"detail": "The lesson could not be generated. Try again."})
            yield f"event: error\ndata: {detail}\n\n"

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
