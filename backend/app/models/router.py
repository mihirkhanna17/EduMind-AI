"""Single entry point for every Gemini call in Edumind."""

from __future__ import annotations

import asyncio
import enum
import mimetypes
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
from google import genai
from google.genai import errors, types

from app.config import settings
from app.schemas import GeneratedDiagramData, TeachingPlan


class Task(str, enum.Enum):
    classify_intent = "classify_intent"    # cheap — every turn
    grade_answer = "grade_answer"          # needs judgment
    teach_concept = "teach_concept"
    plan_teaching = "plan_teaching"
    generate_diagram = "generate_diagram"
    generate_simulation = "generate_simulation"
    generate_quiz = "generate_quiz"        # structured output, cheap
    diagram_segment = "diagram_segment"    # vision, once per image — cached forever
    twin_summarize = "twin_summarize"      # batched, once per session end
    track_misconception = "track_misconception"  # cheap, after teach/assess turns
    onboard_dynamic = "onboard_dynamic"    # structured JSON for unknown subjects
    classify_visual = "classify_visual"    # cheap — does this concept need a visual?


ROUTES: dict[Task, str] = {task: settings.gemini_model for task in Task}


def _to_gemini_contents(
    messages: list[dict],
) -> tuple[list[types.Content], str | None]:
    contents = []
    system_instructions = []
    for m in messages:
        role = m["role"]
        if role == "system":
            system_instructions.append(m["content"])
            continue
        parts = [types.Part.from_text(text=m["content"])]
        parts.extend(m.get("parts") or [])
        contents.append(
            types.Content(role="model" if role == "bot" else role, parts=parts)
        )
    system_instruction = "\n\n".join(system_instructions) or None
    return contents, system_instruction


def _require_key() -> str:
    if not settings.gemini_api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Add your Gemini API key to backend/.env."
        )
    return settings.gemini_api_key


async def stream_model(task: Task, messages: list[dict]) -> AsyncIterator[dict]:
    """Stream response text from the Gemini model mapped to `task`."""
    contents, system_instruction = _to_gemini_contents(messages)
    config = types.GenerateContentConfig(system_instruction=system_instruction)
    if task is Task.generate_diagram:
        config.response_mime_type = "application/json"
        config.response_json_schema = GeneratedDiagramData.model_json_schema()
    if task is Task.plan_teaching:
        config.response_mime_type = "application/json"
        config.response_json_schema = TeachingPlan.model_json_schema()
    if task is Task.generate_simulation:
        config.max_output_tokens = 4200
    client = genai.Client(api_key=_require_key())
    try:
        responses = await client.aio.models.generate_content_stream(
            model=ROUTES[task],
            contents=contents,
            config=config,
        )
        async for response in responses:
            if response.text:
                yield {"text": response.text, "replace": False}
    finally:
        await client.aio.aclose()


async def call_model(task: Task, messages: list[dict]) -> str:
    """Collect a response before returning it, retrying a transient provider failure once."""
    for attempt in range(2):
        chunks: list[str] = []
        try:
            async for event in stream_model(task, messages):
                if event["replace"]:
                    chunks = [event["text"]]
                else:
                    chunks.append(event["text"])
            return "".join(chunks)
        except errors.ServerError as exc:
            if attempt == 1 or exc.code not in (500, 502, 503, 504):
                raise
            await asyncio.sleep(0.8)
    raise RuntimeError("The model response could not be collected.")


async def call_model_vision(
    task: Task,
    prompt: str,
    *,
    image_path: str | None = None,
    image_url: str | None = None,
    image_bytes: bytes | None = None,
    mime_type: str | None = None,
) -> str:
    """Send an image with a prompt; callers cache these expensive requests."""
    if image_bytes is not None:
        if mime_type is None:
            raise ValueError("A MIME type is required with image bytes.")
    elif image_path:
        image_bytes = Path(image_path).read_bytes()
    elif image_url:
        async with httpx.AsyncClient() as client:
            response = await client.get(image_url)
            response.raise_for_status()
        image_bytes = response.content
    else:
        raise ValueError("Supply an image path, URL, or bytes.")

    image_source = image_path or image_url or ""
    mime_type = mime_type or mimetypes.guess_type(image_source)[0] or "image/jpeg"
    return await call_model(
        task,
        [
            {
                "role": "user",
                "content": prompt,
                "parts": [
                    types.Part.from_bytes(data=image_bytes, mime_type=mime_type)
                ],
            }
        ],
    )
