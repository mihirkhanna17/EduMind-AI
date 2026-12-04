import base64
import io
import uuid

import httpx
import pymupdf
import pytest
from PIL import Image
from sqlalchemy import update

from app.db import SessionLocal
from app.main import app
from app.models import Document
from app.services import material_reader


def sample_pdf() -> bytes:
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((45, 45), "An unrelated first page")
        page = pdf.new_page()
        page.insert_text((45, 45), "The query comes from the receiving token.")
        page.draw_rect(pymupdf.Rect(20, 80, 90, 160), fill=(1, 0, 0))
        pdf.new_page()
        return pdf.tobytes()


async def account(client):
    details = {
        "email": f"{uuid.uuid4().hex}@example.com", "password": "local-reader-test", "name": "Reader",
    }
    result = await client.post("/auth/signup", json=details)
    assert result.status_code == 200
    user = result.json()
    signed_in = await client.post("/auth/login", json={key: details[key] for key in ("email", "password")})
    assert signed_in.status_code == 200
    assert signed_in.json()["id"] == user["id"]
    return user["id"], {"Authorization": "Bearer " + signed_in.json()["access_token"]}


@pytest.mark.asyncio
async def test_material_reader_opens_exact_page_and_grounds_question_in_selected_crop(monkeypatch):
    observed = []

    async def reply(_task, messages):
        observed.append(messages)
        return r"The receiving token supplies $Q$."

    monkeypatch.setattr(material_reader, "call_model", reply)
    data = sample_pdf()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        user_id, owner = await account(client)
        _, other = await account(client)
        uploaded = await client.post("/documents/upload", params={"user_id": user_id, "subject": "Attention"},
                                     files={"file": ("attention.pdf", data)})
        assert uploaded.status_code == 200
        path = f'/documents/{uploaded.json()["document_id"]}/reader'
        page = path + "/pages/2"

        assert (await client.get(path)).status_code == 401
        assert (await client.get(page, headers=other)).status_code == 404
        assert (await client.get(path, headers=owner)).json()["page_count"] == 3
        assert (await client.get(path + "/pages/4", headers=owner)).status_code == 404
        loaded = await client.get(page, headers=owner)
        assert loaded.headers["cache-control"] == "private, no-store"
        assert loaded.json()["text"] == "The query comes from the receiving token."
        assert base64.b64decode(loaded.json()["image"]).startswith(b"\x89PNG")
        blank = (await client.get(path + "/pages/3", headers=owner)).json()
        assert blank["text"] == "" and blank["image"]

        question = {
            "question": "What does it supply here?",
            "quote": "receiving token",
            "region": [0, 0, 0.4, 0.4],
            "history": [{"role": "user", "content": "What is attention?"}, {"role": "bot", "content": "A way to assign weights."}],
        }
        assert (await client.post(page + "/ask", headers=other, json=question)).status_code == 404
        invalid = await client.post(page + "/ask", headers=owner, json={**question, "region": [0.8, 0, 0.9, 1]})
        assert invalid.status_code == 422
        unrelated = await client.post(page + "/ask", headers=owner, json={**question, "quote": "An unrelated first page"})
        assert unrelated.status_code == 400
        answer = await client.post(page + "/ask", headers=owner, json=question)
        assert answer.status_code == 200
        assert answer.json()["answer"] == "The receiving token supplies $Q$."

    messages, = observed
    assert "Page 2" in messages[1]["content"]
    assert "An unrelated first page" not in messages[1]["content"]
    full, crop = messages[1]["parts"]
    with Image.open(io.BytesIO(full.inline_data.data)) as full_image, Image.open(io.BytesIO(crop.inline_data.data)) as cropped:
        assert cropped.width == round(full_image.width * 0.4)
        assert cropped.height == round(full_image.height * 0.4)
    assert messages[2:4] == question["history"]
    assert messages[-1]["content"] == question["question"]


@pytest.mark.asyncio
async def test_earlier_upload_can_restore_original_without_replacing_saved_document():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        user_id, owner = await account(client)
        data = sample_pdf()
        params = {"user_id": user_id, "subject": "Attention"}
        uploaded = await client.post("/documents/upload", params=params, files={"file": ("attention.pdf", data)})
        doc_id = uploaded.json()["document_id"]
        path = f"/documents/{doc_id}/reader"

        async with SessionLocal() as db:
            await db.execute(update(Document).where(Document.id == doc_id).values(original_data=None, page_count=None))
            await db.commit()

        assert not (await client.get(path, headers=owner)).json()["has_original"]
        fallback = (await client.get(path + "/pages/2", headers=owner)).json()
        assert "receiving token" in fallback["text"] and fallback["image"] is None
        rejected = await client.post(path + "/original", headers=owner, files={"file": ("attention.pdf", b"wrong file")})
        assert rejected.status_code == 400
        restored = await client.post(path + "/original", headers=owner, files={"file": ("attention.pdf", data)})
        assert restored.json() == {"page_count": 3, "has_original": True}
        assert (await client.get(path + "/pages/2", headers=owner)).json()["image"]
        same = await client.post("/documents/upload", params=params, files={"file": ("attention.pdf", data)})
        assert same.json()["document_id"] == doc_id


@pytest.mark.asyncio
async def test_image_only_pdf_is_available_in_library_without_roadmap_text():
    with pymupdf.open() as pdf:
        pdf.new_page().draw_circle((80, 80), 20, fill=(0, 0, 1))
        data = pdf.tobytes()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        user_id, owner = await account(client)
        params = {"user_id": user_id, "subject": "Geometry"}
        uploaded = await client.post("/documents/upload", params=params, files={"file": ("scan.pdf", data)})
        assert uploaded.status_code == 200
        document = uploaded.json()
        assert document["has_indexed_text"] is False
        assert (await client.get("/documents", params=params)).json()["documents"] == [document]
        path = f'/documents/{document["document_id"]}/reader/pages/1'
        page = (await client.get(path, headers=owner)).json()
        assert page["text"] == "" and page["image"]
