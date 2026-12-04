"""Phase 6 verification: pedagogical block generation (mocked model),
lesson storage, response-cache cohort behavior, chunking + retrieval."""

import json
import uuid

import pytest
from sqlalchemy import select

import app.services.teaching as teaching
from app.db import SessionLocal
from app.models import LearnerProfile, LessonBlock, Session, User
from app.services.documents import SourceExcerpt, chunk_text
from app.services.onboarding import seed_concepts_for_user
from app.services import lesson_planning
from app.schemas import TeachingPlan, TeachingSection
from app.services.subject_templates import get_template, seed_builtin_templates
from app.services.teaching import (
    generate_lesson_streaming,
    parse_lesson,
)

PLAN = TeachingPlan(
    focus="Use array indexes", approach="Start with a trace",
    sections=[
        TeachingSection(title="Trace an index", purpose="Follow a concrete lookup"),
        TeachingSection(title="Where the index can go", purpose="Show the bounds"),
    ],
    next_step="",
)
LESSON_JSON = "<<<section_1>>>\ncontent for the trace\n<<<section_2>>>\ncontent for the bounds"


@pytest.fixture(autouse=True)
def planner(monkeypatch):
    planned_contexts = []

    async def fake_plan(task, messages):
        planned_contexts.append(json.loads(messages[-1]["content"]))
        return PLAN.model_dump_json()

    monkeypatch.setattr(lesson_planning, "call_model", fake_plan)
    return planned_contexts


async def setup_user_session():
    async with SessionLocal() as db:
        await seed_builtin_templates(db)
        user = User(email=f"teach-{uuid.uuid4().hex[:10]}@example.com", name="T")
        db.add(user)
        await db.commit()
        template = await get_template(db, "Computer Science")
        concepts = await seed_concepts_for_user(db, user.id, template)
        session = Session(user_id=user.id, mode="teach")
        db.add(session)
        await db.commit()
        arrays = next(c for c in concepts if c.name == "Arrays")
        return user.id, session.id, arrays.id


def fake_stream(counter):
    async def fake_stream_model(task, messages):
        counter["n"] += 1
        # stream in 3 chunks to exercise delta assembly
        third = len(LESSON_JSON) // 3
        yield {"text": LESSON_JSON[:third], "replace": False}
        yield {"text": LESSON_JSON[third : 2 * third], "replace": False}
        yield {"text": LESSON_JSON[2 * third :], "replace": False}

    return fake_stream_model


def mock_visual_classifier(
    monkeypatch,
    reply='{"image": false, "image_query": "", "simulation": false, "sim_query": ""}',
):
    async def fake_call_model(task, messages):
        return reply

    monkeypatch.setattr(teaching, "call_model", fake_call_model)


@pytest.mark.asyncio
async def test_lesson_generation_uses_planned_titles_and_order(monkeypatch, planner):
    counter = {"n": 0}
    monkeypatch.setattr(teaching, "stream_model", fake_stream(counter))
    mock_visual_classifier(monkeypatch)
    user_id, session_id, concept_id = await setup_user_session()

    async with SessionLocal() as db:
        db.add(LearnerProfile(
            user_id=user_id, goals={"main_goal": "Debug out-of-bounds errors"},
            learning_prefs={"style": "Worked examples"}, time_constraints={"daily": "15 minutes"},
        ))
        await db.commit()
        events = [
            e
            async for e in generate_lesson_streaming(db, user_id, session_id, concept_id)
        ]

    deltas = [e for e in events if e["event"] == "delta"]
    done = events[-1]
    assert len(deltas) == 3
    assert done["event"] == "done"
    assert [b["content"].splitlines()[0] for b in done["blocks"]] == [
        "## Trace an index", "## Where the index can go",
    ]
    assert planner[0]["learner"]["workspace_topic"] == "Arrays"
    assert planner[0]["learner"]["goals"]["main_goal"] == "Debug out-of-bounds errors"
    assert planner[0]["learner"]["preferences"]["style"] == "Worked examples"

    async with SessionLocal() as db:
        rows = (
            await db.scalars(
                select(LessonBlock).where(LessonBlock.session_id == session_id)
            )
        ).all()
    assert len(rows) == 2
    assert all(r.concept_id == concept_id for r in rows)


@pytest.mark.asyncio
async def test_identical_lesson_is_cached_and_start_fresh_replans(monkeypatch, planner):
    counter = {"n": 0}
    monkeypatch.setattr(teaching, "stream_model", fake_stream(counter))
    mock_visual_classifier(monkeypatch)
    user_id, session_id, concept_id = await setup_user_session()

    async with SessionLocal() as db:
        [e async for e in generate_lesson_streaming(db, user_id, session_id, concept_id)]
        events2 = [
            e async for e in generate_lesson_streaming(db, user_id, session_id, concept_id)
        ]
        assert counter["n"] == len(planner) == 1
        [e async for e in generate_lesson_streaming(db, user_id, session_id, concept_id, refresh=True)]

    assert counter["n"] == len(planner) == 2
    cached_delta = next(e for e in events2 if e["event"] == "delta")
    assert cached_delta.get("cached") is True
    # Each run, including the cached lesson, has its own saved branch anchors.
    async with SessionLocal() as db:
        rows = (
            await db.scalars(
                select(LessonBlock).where(LessonBlock.session_id == session_id)
            )
        ).all()
    assert len(rows) == 6


@pytest.mark.asyncio
async def test_reference_material_bypasses_cache_and_reaches_planner(monkeypatch, planner):
    counter = {"n": 0}
    monkeypatch.setattr(teaching, "stream_model", fake_stream(counter))
    mock_visual_classifier(monkeypatch)

    async def fake_search(db, user_id, q, **kwargs):
        return [SourceExcerpt(1, 1, "notes.pptx", "pptx", 4, "chunk from the student's own slides")]

    monkeypatch.setattr(teaching, "search_sources", fake_search)
    user_id, session_id, concept_id = await setup_user_session()

    async with SessionLocal() as db:
        [e async for e in generate_lesson_streaming(db, user_id, session_id, concept_id, "my slides")]
        [e async for e in generate_lesson_streaming(db, user_id, session_id, concept_id, "my slides")]

    assert counter["n"] == 2  # personal-material lessons are never cache-shared
    assert planner[0]["course_sources"][0]["from"] == "notes.pptx, slide 4"


def test_parse_lesson_rejects_empty():
    with pytest.raises(ValueError):
        parse_lesson("   ", PLAN)


def test_parse_lesson_preserves_plain_markdown():
    raw = "### A concrete example\n\nFollow what happens to the index."
    assert parse_lesson(raw, PLAN) == [{"type": "section", "content": raw}]


@pytest.mark.asyncio
async def test_visual_need_event_emitted_and_cached(monkeypatch):
    counter = {"n": 0}
    monkeypatch.setattr(teaching, "stream_model", fake_stream(counter))
    calls = {"n": 0}

    async def fake_call_model(task, messages):
        calls["n"] += 1
        return '{"image": true, "image_query": "array memory layout diagram", "simulation": true, "sim_query": "array indexing animation"}'

    monkeypatch.setattr(teaching, "call_model", fake_call_model)
    user_id, session_id, concept_id = await setup_user_session()

    async with SessionLocal() as db:
        events1 = [e async for e in teaching.generate_lesson_streaming(db, user_id, session_id, concept_id)]
        events2 = [e async for e in teaching.generate_lesson_streaming(db, user_id, session_id, concept_id)]

    visual = next(e for e in events1 if e["event"] == "visual")
    assert visual["image"] is True and visual["simulation"] is True  # judged independently
    assert "animation" in visual["sim_query"]
    assert "diagram" in visual["image_query"]
    assert any(e["event"] == "visual" for e in events2)
    assert calls["n"] == 1  # classifier decision cached per concept


def test_chunk_text_overlaps_and_covers():
    text = "x" * 3000
    chunks = chunk_text(text)
    assert all(len(c) <= 1200 for c in chunks)
    assert sum(len(c) for c in chunks) >= 3000  # overlap ⇒ total exceeds source
