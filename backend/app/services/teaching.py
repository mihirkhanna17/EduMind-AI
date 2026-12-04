"""Stream and store lessons with a structure chosen by the teaching planner."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from dataclasses import asdict
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Concept, LessonBlock
from app.models.router import ROUTES, Task, call_model, stream_model
from app.schemas import TeachingPlan
from app.services.documents import SourceExcerpt, search_sources
from app.services.lesson_planning import planned_teaching_messages, read_learner_context
from app.services.response_cache import cache

_SECTION_MARKER = re.compile(r"^<<<\s*(section_\d+)\s*>>>[ \t]*$", re.MULTILINE)


async def lesson_sources(
    db: AsyncSession, user_id: int, concept: Concept, reference_query: str | None = None,
) -> list[SourceExcerpt]:
    return await search_sources(
        db, user_id, reference_query or concept.name, subject=concept.subject, concept_id=concept.id,
    )


def source_context(sources: list[SourceExcerpt]) -> list[dict]:
    return [
        {"citation": f"[{i}]", "from": source.label, "excerpt": source.content}
        for i, source in enumerate(sources, start=1)
    ]


def parse_lesson(raw: str, plan: TeachingPlan) -> list[dict]:
    parts = _SECTION_MARKER.split(raw)
    if len(parts) == 1:
        if not raw.strip():
            raise ValueError("The teacher returned an empty lesson.")
        return [{"type": "section", "content": raw.strip()}]
    titles = {f"section_{i}": " ".join(section.title.split()) for i, section in enumerate(plan.sections, 1)}
    blocks = [{"type": "section", "content": parts[0].strip()}] if parts[0].strip() else []
    for marker, body in zip(parts[1::2], parts[2::2]):
        if body.strip():
            title = titles.get(marker)
            blocks.append({"type": "section", "content": f"## {title}\n\n{body.strip()}" if title else body.strip()})
    if not blocks:
        raise ValueError("The teacher returned an empty lesson.")
    return blocks


async def store_lesson(
    db: AsyncSession,
    session_id: int,
    concept_id: int,
    blocks: list[dict],
    parent_block_id: int | None = None,
    *,
    sources: list[SourceExcerpt] | None = None,
) -> list[LessonBlock]:
    rows = []
    generation_id = uuid4().hex
    for index, b in enumerate(blocks):
        row = LessonBlock(
            session_id=session_id,
            concept_id=concept_id,
            type=b["type"],
            content=b["content"],
            generation_id=generation_id,
            source_chunk_ids=[source.chunk_id for source in sources] if index == 0 and sources else None,
            parent_block_id=parent_block_id,
        )
        db.add(row)
        rows.append(row)
    await db.commit()
    return rows


async def generate_lesson_streaming(
    db: AsyncSession,
    user_id: int,
    session_id: int,
    concept_id: int,
    reference_query: str | None = None,
    *,
    refresh: bool = False,
) -> AsyncIterator[dict]:
    """Yields {"event": "delta", "text": ...} during generation, then one
    {"event": "done", "blocks": [...]} with stored block ids.

    Cache hit → a single delta with the full lesson, then done (blocks are
    still stored per session so branching has anchors)."""
    concept, learner = await read_learner_context(db, user_id, concept_id)
    if concept is None:
        raise ValueError(f"Concept {concept_id} not found")
    retrieved = await lesson_sources(db, user_id, concept, reference_query)
    context = {
        "request": f"Teach me {concept.name}.",
        "learner": learner,
        "course_sources": source_context(retrieved),
    }
    identity = json.dumps(
        [user_id, concept_id, ROUTES[Task.plan_teaching], ROUTES[Task.teach_concept], context],
        sort_keys=True,
    )
    cache_key = f"planned-lesson:{sha256(identity.encode()).hexdigest()}"
    cached = cache.get(cache_key) if not retrieved and not refresh else None
    if cached is None:
        plan, messages = await planned_teaching_messages(context, lesson=True)
        collected: list[str] = []
        async for event in stream_model(Task.teach_concept, messages):
            if event["replace"]:
                collected = [event["text"]]
                yield {"event": "replace", "text": event["text"]}
            else:
                collected.append(event["text"])
                yield {"event": "delta", "text": event["text"]}
        blocks = parse_lesson("".join(collected), plan)
    else:
        blocks = json.loads(cached)
        yield {"event": "delta", "text": "\n\n".join(block["content"] for block in blocks), "cached": True}

    rows = await store_lesson(db, session_id, concept_id, blocks, sources=retrieved)
    if not retrieved and cached is None:
        cache.set(cache_key, json.dumps(blocks))
    yield {
        "event": "done",
        "blocks": [
            {"id": r.id, "type": r.type, "content": r.content} for r in rows
        ],
        "sources": [asdict(source) for source in retrieved],
    }

    # Visualization-need agent: one cheap call, cached per concept. It decides
    # image and simulation INDEPENDENTLY — a topic can deserve both, either,
    # or neither. The frontend auto-fetches images and offers simulations.
    suggestion = await classify_visual_need(concept)
    if suggestion["image"] or suggestion["simulation"]:
        yield {"event": "visual", **suggestion}


_VISUAL_PROMPT = """A student just finished a text lesson on "{concept}" ({subject}).
Judge, for THIS specific topic, each of these independently:

1. image — would a labeled diagram, illustration, or real photo significantly
   deepen understanding? (structures, setups, spatial relationships, anatomy,
   apparatus, geometry of the situation…)
2. simulation — would an interactive/animated demonstration significantly
   deepen understanding? (motion, processes over time, algorithms, cause-effect
   the student can manipulate…)

Both can be true, one, or neither — judge from the nature of the topic itself.

Return JSON only:
{{"image": true|false, "image_query": "<specific image search phrase, e.g. 'torque on a rotating rigid body labeled diagram'>",
 "simulation": true|false, "sim_query": "<what the simulation should demonstrate>"}}"""


async def classify_visual_need(concept) -> dict:
    """Cheap-model check, cached per concept forever."""
    cache_key = f"visual2:{concept.id}"
    cached = cache.get(cache_key)
    if cached is not None:
        return json.loads(cached)
    try:
        raw = await call_model(
            Task.classify_visual,
            [
                {
                    "role": "user",
                    "content": _VISUAL_PROMPT.format(
                        concept=concept.name, subject=concept.subject
                    ),
                }
            ],
        )
        from app.services.assessment import _extract_json_value

        data = _extract_json_value(raw)
        result = {
            "image": bool(data.get("image")),
            "image_query": str(data.get("image_query") or concept.name),
            "simulation": bool(data.get("simulation")),
            "sim_query": str(data.get("sim_query") or concept.name),
        }
    except Exception:
        result = {"image": False, "image_query": "", "simulation": False, "sim_query": ""}
    cache.set(cache_key, json.dumps(result), ttl_seconds=30 * 24 * 3600)
    return result


async def generate_lesson(
    db: AsyncSession,
    user_id: int,
    session_id: int,
    concept_id: int,
    reference_query: str | None = None,
) -> list[LessonBlock]:
    """Non-streaming variant used by the graph's teaching node."""
    result: list[LessonBlock] = []
    async for event in generate_lesson_streaming(
        db, user_id, session_id, concept_id, reference_query
    ):
        if event["event"] == "done":
            ids = [b["id"] for b in event["blocks"]]
            result = (
                await db.scalars(select(LessonBlock).where(LessonBlock.id.in_(ids)))
            ).all()
    return list(result)
