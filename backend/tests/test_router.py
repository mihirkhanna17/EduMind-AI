"""Routing and streaming verification, with the Gemini client mocked."""

from types import SimpleNamespace

import pytest
from google.genai.errors import ServerError

import app.models.router as router
from app.models.router import ROUTES, Task, call_model, call_model_vision, stream_model


class FakeModels:
    def __init__(self, captured, chunks=None):
        self.captured = captured
        self.chunks = chunks or ["Hello", " ", "world"]

    async def generate_content_stream(self, **kwargs):
        self.captured.update(kwargs)

        async def stream():
            for text in self.chunks:
                yield SimpleNamespace(text=text)

        return stream()


class FakeClient:
    def __init__(self, captured, chunks=None, api_key=None):
        captured["api_key"] = api_key
        self.aio = SimpleNamespace(
            models=FakeModels(captured, chunks),
            aclose=self.aclose,
        )

    async def aclose(self):
        pass


def fake_client_factory(captured, chunks=None):
    return lambda api_key: FakeClient(captured, chunks, api_key)


def test_every_task_has_a_route():
    assert set(ROUTES) == set(Task)
    assert all(isinstance(bot, str) and bot for bot in ROUTES.values())


def test_all_tasks_use_gemini():
    assert set(ROUTES.values()) == {router.settings.gemini_model}


@pytest.mark.asyncio
async def test_nonstreaming_retry_discards_incomplete_provider_output(monkeypatch):
    attempts = 0

    async def fake_stream(task, messages):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            yield {"text": "incomplete", "replace": False}
            raise ServerError(503, {"error": {"message": "Busy", "status": "UNAVAILABLE"}})
        yield {"text": "complete", "replace": False}

    monkeypatch.setattr(router, "stream_model", fake_stream)
    assert await call_model(Task.teach_concept, [{"role": "user", "content": "continue"}]) == "complete"
    assert attempts == 2


@pytest.mark.asyncio
async def test_call_model_collects_streamed_text(monkeypatch):
    captured = {}
    monkeypatch.setattr(router.genai, "Client", fake_client_factory(captured, ["Hello", " there"]))
    monkeypatch.setattr(router.settings, "gemini_api_key", "test-key")

    result = await call_model(Task.classify_intent, [{"role": "user", "content": "x"}])
    assert result == "Hello there"


@pytest.mark.asyncio
async def test_call_model_routes_to_mapped_bot(monkeypatch):
    captured = {}
    monkeypatch.setattr(router.genai, "Client", fake_client_factory(captured))
    monkeypatch.setattr(router.settings, "gemini_api_key", "test-key")

    result = await call_model(
        Task.teach_concept,
        [
            {"role": "system", "content": "Be concise."},
            {"role": "bot", "content": "Earlier response."},
            {"role": "user", "content": "hi"},
        ],
    )

    assert result == "Hello world"
    assert captured["model"] == ROUTES[Task.teach_concept]
    assert captured["api_key"] == "test-key"
    assert captured["contents"][0].role == "model"
    assert captured["contents"][1].role == "user"
    assert captured["config"].system_instruction == "Be concise."


@pytest.mark.asyncio
async def test_stream_model_yields_deltas(monkeypatch):
    captured = {}
    monkeypatch.setattr(router.genai, "Client", fake_client_factory(captured))
    monkeypatch.setattr(router.settings, "gemini_api_key", "test-key")

    deltas = [d["text"] async for d in stream_model(Task.classify_intent, [{"role": "user", "content": "x"}])]

    assert deltas == ["Hello", " ", "world"]
    assert captured["model"] == ROUTES[Task.teach_concept]


@pytest.mark.asyncio
async def test_call_model_vision_sends_inline_image(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr(router.genai, "Client", fake_client_factory(captured))
    monkeypatch.setattr(router.settings, "gemini_api_key", "test-key")
    image = tmp_path / "diagram.png"
    image.write_bytes(b"image-bytes")

    await call_model_vision(
        Task.diagram_segment,
        "Describe this diagram.",
        image_path=str(image),
    )

    parts = captured["contents"][0].parts
    assert parts[0].text == "Describe this diagram."
    assert parts[1].inline_data.mime_type == "image/png"
    assert parts[1].inline_data.data == b"image-bytes"


@pytest.mark.asyncio
async def test_missing_api_key_raises(monkeypatch):
    monkeypatch.setattr(router.settings, "gemini_api_key", "")
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        await call_model(Task.classify_intent, [{"role": "user", "content": "x"}])
