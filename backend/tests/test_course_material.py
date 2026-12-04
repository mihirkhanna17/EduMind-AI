import io
import json
import uuid

import httpx
import pymupdf
import pytest
from pptx import Presentation
from pptx.util import Inches
from sqlalchemy import func, select

from app.db import SessionLocal
from app.main import app
from app.models import Concept, ConceptMaterial, Session, User
from app.services import lesson_planning, material_roadmap, teaching
from app.services.documents import SourceExcerpt, material_chunks


def make_pdf(text: str) -> bytes:
    with pymupdf.open() as pdf:
        for _ in range(12):
            pdf.new_page()
        pdf.new_page().insert_text((20, 40), text)
        return pdf.tobytes()


def make_deck(text: str) -> bytes:
    presentation = Presentation()
    presentation.slides.add_slide(presentation.slide_layouts[6])
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    shape = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1))
    shape.text_frame.text = text
    slide.notes_slide.notes_text_frame.text = "Use the professor's proof outline."
    buffer = io.BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


def test_material_extraction_keeps_original_page_and_slide_numbers():
    assert material_chunks("week-4.pdf", make_pdf("A late-page definition.")) == (
        "pdf", [(13, "A late-page definition.")],
    )
    source_type, slides = material_chunks("week-4.pptx", make_deck("Definition from the professor."))
    assert source_type == "pptx"
    assert slides[0][0] == 2
    assert "Definition from the professor." in slides[0][1]
    assert "Use the professor's proof outline." in slides[0][1]
    with pytest.raises(ValueError, match="could not be read"):
        material_chunks("broken.pdf", b"invalid")


@pytest.mark.asyncio
async def test_roadmap_processes_every_batch(monkeypatch):
    sources = [
        SourceExcerpt(i, i // 40 + 1, "lecture.pdf", "pdf", i, f"Topic {i}: " + "content " * 145)
        for i in range(1, 85)
    ]
    examined = []

    async def fake_roadmap(_task, messages):
        excerpts = messages[0]["content"].split("<excerpts>\n", 1)[1].split("\n</excerpts>", 1)[0]
        records = [json.loads(line) for line in excerpts.splitlines()]
        examined.extend(record["id"] for record in records)
        return json.dumps([{"name": "Course topic", "source_ids": [records[-1]["id"]]}])

    monkeypatch.setattr(material_roadmap, "call_model", fake_roadmap)
    topics, evidence = await material_roadmap.build_material_roadmap("Algorithms", sources)
    assert examined == [source.chunk_id for source in sources]
    assert len(topics) == 1
    assert len(evidence["course topic"]) > 1
    assert sources[-1].chunk_id in evidence["course topic"]


@pytest.mark.asyncio
async def test_roadmap_accepts_topics_with_extra_citations(monkeypatch):
    sources = [
        SourceExcerpt(i, 1, "lecture.pdf", "pdf", i, f"Evidence {i}")
        for i in range(1, 15)
    ]

    async def fake_roadmap(_task, messages):
        return json.dumps([
            {"name": "Gradient descent", "source_ids": [999, 7, 7, 3, 5, 2, 4, 1, 6, 8, 9, 10]},
            {"name": "Learning rate", "prerequisites": ["Gradient descent"], "source_ids": [11]},
        ])

    monkeypatch.setattr(material_roadmap, "call_model", fake_roadmap)
    topics, evidence = await material_roadmap.build_material_roadmap("Deep Learning", sources)

    assert [topic.name for topic in topics] == ["Gradient descent", "Learning rate"]
    assert topics[1].prerequisites == ["Gradient descent"]
    assert evidence == {"gradient descent": set(range(1, 9)), "learning rate": {11}}


@pytest.mark.asyncio
async def test_upload_multiple_materials_and_restore_the_grounded_lesson(monkeypatch):
    async with SessionLocal() as db:
        user, other = [
            User(name=name, email=f"{uuid.uuid4().hex}@example.com")
            for name in ["Learner", "Other learner"]
        ]
        db.add_all([user, other])
        await db.flush()
        session = Session(user_id=user.id)
        topic = Concept(user_id=user.id, name="Predicting loop behavior", subject="Algorithms")
        db.add_all([session, topic])
        await db.commit()
        user_id, other_id, session_id, topic_id = user.id, other.id, session.id, topic.id

    roadmap_inputs = []
    lesson_inputs = []

    async def fake_roadmap(_task, messages):
        excerpts = messages[0]["content"].split("<excerpts>\n", 1)[1].split("\n</excerpts>", 1)[0]
        records = [json.loads(line) for line in excerpts.splitlines()]
        roadmap_inputs.append(records)
        return json.dumps([{"name": "Predicting loop behavior", "source_ids": [row["id"] for row in records]}])

    async def fake_teach(_task, messages):
        lesson_inputs.append(messages[-1]["content"])
        yield {"text": f"<<<section_1>>>\nRule {len(lesson_inputs)}.", "replace": False}

    async def fake_plan(_task, _messages):
        return json.dumps({
            "focus": "Loop behavior", "approach": "Work through an invariant",
            "sections": [{"title": "The invariant", "purpose": "Connect the examples"}], "next_step": "",
        })

    async def fake_visual(_concept):
        return {"image": False, "simulation": False}

    monkeypatch.setattr(material_roadmap, "call_model", fake_roadmap)
    monkeypatch.setattr(lesson_planning, "call_model", fake_plan)
    monkeypatch.setattr(teaching, "stream_model", fake_teach)
    monkeypatch.setattr(teaching, "classify_visual_need", fake_visual)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        topic_params = {"user_id": user_id, "concept_id": topic_id}
        stream_params = {**topic_params, "session_id": session_id}
        assert (await client.get("/teach/stream", params=stream_params)).status_code == 200
        assert (await client.get("/teach/lessons", params=topic_params)).json()["blocks"]

        async def upload(subject, filename, data):
            response = await client.post(
                "/documents/upload", params={"user_id": user_id, "subject": subject},
                files={"file": (filename, data)},
            )
            assert response.status_code == 200, response.text
            return response.json()["document_id"]

        pdf = make_pdf("An invariant is true at the start of every iteration.")
        pdf_id = await upload("Algorithms", "lecture.pdf", pdf)
        assert await upload("Algorithms", "lecture.pdf", pdf) == pdf_id
        deck_id = await upload("Algorithms", "tutorial.pptx", make_deck("Maintenance is the induction step."))
        await upload("Physics", "other.pdf", make_pdf("Predicting loop behavior unrelated physics material."))

        selection = {"user_id": user_id, "subject": "Algorithms", "document_ids": [pdf_id, deck_id]}
        foreign = await client.post("/documents/roadmap", json={**selection, "user_id": other_id})
        assert foreign.status_code == 404
        assert not roadmap_inputs
        for _ in range(2):
            roadmap = await client.post("/documents/roadmap", json=selection)
            assert roadmap.status_code == 200, roadmap.text
            assert roadmap.json()["topics"] == [{"id": topic_id, "name": "Predicting loop behavior"}]
            assert roadmap.json()["added_concepts"] == []

        assert {item["from"] for item in roadmap_inputs[0]} == {"lecture.pdf, page 13", "tutorial.pptx, slide 2"}
        library = await client.get("/documents", params={"user_id": user_id, "subject": "Algorithms"})
        assert {doc["document_id"] for doc in library.json()["documents"]} == {pdf_id, deck_id}
        stale = await client.get("/teach/lessons", params=topic_params)
        assert stale.json() == {"blocks": [], "sources": [], "has_material": True}
        for _ in range(2):
            stream = await client.get("/teach/stream", params=stream_params)
            done = next(event for event in stream.text.split("\n\n") if event.startswith("event: done"))
            lesson = json.loads(done.split("data: ", 1)[1])
            assert {source["document_id"] for source in lesson["sources"]} == {pdf_id, deck_id}
        assert "An invariant is true" in lesson_inputs[-1]
        assert "Maintenance is the induction step" in lesson_inputs[-1]
        assert "unrelated physics material" not in lesson_inputs[-1]

        restored = (await client.get("/teach/lessons", params=topic_params)).json()
        assert restored["sources"] == lesson["sources"]
        assert restored["blocks"] == lesson["blocks"]
        assert restored["blocks"][0]["content"] == "## The invariant\n\nRule 3."

    async with SessionLocal() as db:
        assert await db.scalar(
            select(func.count()).select_from(ConceptMaterial).where(ConceptMaterial.concept_id == topic_id)
        ) == 2


@pytest.mark.asyncio
async def test_onboarding_builds_only_material_topics_before_a_generic_curriculum(monkeypatch):
    from app.api import onboarding

    async def unexpected_template(*args):
        raise AssertionError("Material-first onboarding used a generic starter template")

    async def fake_roadmap(_task, messages):
        excerpt = messages[0]["content"].split("<excerpts>\n", 1)[1].splitlines()[0]
        source = json.loads(excerpt)
        assert "refraction" in source["text"]
        return json.dumps([{"name": "Refraction in glass", "source_ids": [source["id"]]}])

    monkeypatch.setattr(onboarding, "get_or_create_template", unexpected_template)
    monkeypatch.setattr(material_roadmap, "call_model", fake_roadmap)
    async with SessionLocal() as db:
        user = User(name="Learner", email=f"{uuid.uuid4().hex}@example.com")
        db.add(user)
        await db.commit()
        user_id = user.id

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        selection = {"user_id": user_id, "subject": "Physics"}
        upload = await client.post("/documents/upload", params=selection, files={
            "file": ("optics.pdf", make_pdf("Light bends by refraction when it enters glass.")),
        })
        assert upload.status_code == 200
        assert (await client.get("/graph", params=selection)).json()["nodes"] == []
        completed = await client.post("/onboarding/complete", json={
            **selection, "document_ids": [upload.json()["document_id"]], "goals": {"main_goal": "Learn optics"},
        })
        assert completed.status_code == 200, completed.text
        assert [topic["name"] for topic in completed.json()["seeded_concepts"]] == ["Refraction in glass"]
        concept_id = completed.json()["seeded_concepts"][0]["id"]
        stored = await client.get("/teach/lessons", params={"user_id": user_id, "concept_id": concept_id})
        assert stored.json()["has_material"] is True
