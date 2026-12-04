"""Image Agent: sourcing (upload / web-fetch / generate) + universal crop-and-ask.

Cost rules enforced here:
- ONE vision call per image, on ingest (segmentation) — regions cached forever
  in diagrams.regions; "what is this" clicks are answered from cache, zero calls.
- Generated diagrams get their regions from the same generation call (the model
  knows where it drew things) — zero vision calls ever.
- Arbitrary crops: one vision call, cached in crop_cache keyed by
  sha256(diagram_id : rounded bbox) so similar crops across students are free.
- Questions about a known region are TEXT calls grounded in the cached
  description — never a repeat vision call.
"""

from __future__ import annotations

import hashlib
import io
import json
import pathlib
import uuid
from xml.etree import ElementTree

import httpx
import pymupdf
from PIL import Image, ImageOps
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.models import CropCache, Diagram
from app.models.router import Task, call_model, call_model_vision
from app.schemas import GeneratedDiagramData
from app.services.assessment import _extract_json_value

MEDIA_DIR = pathlib.Path(__file__).resolve().parents[2] / "media"
MEDIA_DIR.mkdir(exist_ok=True)

_SEGMENT_PROMPT = """Identify the labeled/meaningful regions of this educational image.

Return a JSON array only (no prose, no fences). Each region:
{"label": "<short name>", "bbox": [x, y, w, h], "description": "<2-3 sentences: what it is and its role in the diagram>"}

bbox values are normalized 0.0-1.0 relative to image width/height (x,y = top-left).
Return 3-12 regions covering the diagram's meaningful parts."""

_CROP_PROMPT = """This image is the area the student selected in a larger educational diagram.
Describe the visible labels and structures in 2-4 sentences and explain their role when the
visible evidence supports it. Acknowledge any important context outside the crop.
Answer with the description only."""

_REGION_QA_PROMPT = """A student is studying a diagram ("{context}") and asked about one region of it.

Region: {label}
What that region shows: {description}

Student's question: {question}

Answer concisely in markdown using the region description and your knowledge.
If the question can't be answered from this region, say which part of the diagram to look at instead."""

_GENERATE_PROMPT = """Create a clean educational diagram for this description: {description}

Return an SVG with viewBox="0 0 800 600", a white background, readable text, and
flat colors. Use SVG primitives and text only, without code or external references.
List meaningful regions you drew, with a unique name, concise explanation, and
bbox coordinates [x, y, width, height] normalized relative to the 800x600 canvas."""


def _round_bbox(bbox: list[float]) -> list[float]:
    """2-decimal rounding ⇒ crops within ~1% land on the same cache key."""
    return [round(float(v), 2) for v in bbox]


def crop_cache_key(diagram_id: int, bbox: list[float]) -> str:
    payload = f"pixels:{diagram_id}:{json.dumps(_round_bbox(bbox))}"
    return hashlib.sha256(payload.encode()).hexdigest()


def crop_png(data: bytes, bbox: list[float] | tuple[float, float, float, float], *, is_svg: bool) -> bytes:
    if is_svg:
        with pymupdf.open(stream=data, filetype="svg") as svg:
            page = svg[0]
            scale = min(2.0, 2400 / max(page.rect.width, page.rect.height))
            data = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")
    with Image.open(io.BytesIO(data)) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
        x, y, w, h = bbox
        left = min(image.width - 1, round(x * image.width))
        top = min(image.height - 1, round(y * image.height))
        right = min(image.width, max(left + 1, round((x + w) * image.width)))
        bottom = min(image.height, max(top + 1, round((y + h) * image.height)))
        crop = image.crop((left, top, right, bottom))
        crop.thumbnail((1600, 1600))
        flattened = Image.new("RGB", crop.size, "white")
        flattened.paste(crop, mask=crop.getchannel("A"))
        output = io.BytesIO()
        flattened.save(output, "PNG")
    return output.getvalue()


async def _read_diagram(image_url: str) -> tuple[bytes, bool]:
    if image_url.startswith("/media/"):
        path = MEDIA_DIR / pathlib.PurePosixPath(image_url).name
        return await run_in_threadpool(path.read_bytes), path.suffix.lower() == ".svg"
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
        response = await client.get(image_url)
        response.raise_for_status()
    return response.content, response.headers.get("content-type", "").startswith("image/svg+xml")


async def segment_image(image_path: str | None = None, image_url: str | None = None) -> list[dict]:
    """The one-time vision call. Returns validated region dicts."""
    raw = await call_model_vision(
        Task.diagram_segment, _SEGMENT_PROMPT, image_path=image_path, image_url=image_url
    )
    regions = _extract_json_value(raw)
    if not isinstance(regions, list):
        raise ValueError("Segmentation did not return a list")
    return [
        {
            "label": str(r["label"]),
            "bbox": _round_bbox(r["bbox"]),
            "description": str(r["description"]),
        }
        for r in regions
        if r.get("label") and r.get("bbox") and r.get("description")
    ]


async def ingest_uploaded_image(
    db: AsyncSession,
    filename: str,
    data: bytes,
    document_id: int | None = None,
    concept_id: int | None = None,
) -> Diagram:
    ext = pathlib.Path(filename).suffix.lower() or ".png"
    name = f"{uuid.uuid4().hex}{ext}"
    path = MEDIA_DIR / name
    path.write_bytes(data)
    regions = await segment_image(image_path=str(path))
    diagram = Diagram(
        document_id=document_id,
        concept_id=concept_id,
        image_url=f"/media/{name}",
        source="upload",
        regions=regions,
    )
    db.add(diagram)
    await db.commit()
    return diagram


async def search_web_images(query: str) -> list[str]:
    """Collect candidate images. Prefers SerpAPI (Google Images),
    falls back to Google Programmable Search if configured."""
    if settings.serpapi_key:
        async with httpx.AsyncClient(timeout=25) as client:
            resp = await client.get(
                "https://serpapi.com/search.json",
                params={
                    "engine": "google_images",
                    "q": query,
                    "api_key": settings.serpapi_key,
                    "safe": "active",
                },
            )
            resp.raise_for_status()
            results = resp.json().get("images_results") or []
        return list(dict.fromkeys(
            source for result in results[:5] for key in ("original", "thumbnail")
            if (source := result.get(key)) and source.startswith(("https://", "http://"))
        ))

    if settings.image_search_api_key and settings.image_search_cx:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.get(
                "https://www.googleapis.com/customsearch/v1",
                params={
                    "key": settings.image_search_api_key,
                    "cx": settings.image_search_cx,
                    "q": query,
                    "searchType": "image",
                    "num": 3,
                    "safe": "active",
                },
            )
            resp.raise_for_status()
            items = resp.json().get("items") or []
        if not items:
            raise ValueError(f"No image results for {query!r}")
        return [item["link"] for item in items if item.get("link")]

    raise RuntimeError(
        "Image search is not configured. Set SERPAPI_KEY (preferred) or "
        "IMAGE_SEARCH_API_KEY + IMAGE_SEARCH_CX in backend/.env."
    )


async def ingest_web_image(db: AsyncSession, query: str, concept_id: int | None = None) -> Diagram:
    urls = await search_web_images(query)
    async with httpx.AsyncClient(timeout=7, follow_redirects=True) as client:
        for url in urls:
            try:
                response = await client.get(url)
                response.raise_for_status()
                content_type = response.headers.get("content-type", "")
                if not content_type.startswith("image/") or len(response.content) > 15 * 1024**2:
                    continue
                image = await run_in_threadpool(
                    crop_png, response.content, [0, 0, 1, 1], is_svg=content_type.startswith("image/svg+xml"),
                )
                break
            except (httpx.HTTPError, ValueError, OSError, pymupdf.FileDataError):
                continue
        else:
            raise ValueError("No downloadable images were found. Try another search or generate a diagram.")

    name = f"{uuid.uuid4().hex}.png"
    path = MEDIA_DIR / name
    path.write_bytes(image)
    try:
        regions = await segment_image(image_path=str(path))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    diagram = Diagram(image_url=f"/media/{name}", source="web", regions=regions, concept_id=concept_id)
    db.add(diagram)
    await db.commit()
    return diagram


async def generate_diagram(db: AsyncSession, description: str, concept_id: int | None = None) -> Diagram:
    """Schematic content: model draws SVG and reports its own regions —
    no vision call needed, ever, for generated diagrams."""
    raw = await call_model(
        Task.generate_diagram,
        [{"role": "user", "content": _GENERATE_PROMPT.format(description=description)}],
    )
    generated = GeneratedDiagramData.model_validate_json(raw)
    svg = generated.svg.strip()
    try:
        root = ElementTree.fromstring(svg)
    except ElementTree.ParseError as exc:
        raise ValueError("The generated diagram was incomplete. Try a shorter description.") from exc
    if root.tag.rsplit("}", 1)[-1] != "svg":
        raise ValueError("The generated diagram did not contain an SVG.")
    regions = [
        {
            "label": region.label,
            "bbox": _round_bbox(region.bbox),
            "description": region.description,
        }
        for region in generated.regions
        if len(region.bbox) == 4
    ]

    name = f"{uuid.uuid4().hex}.svg"
    (MEDIA_DIR / name).write_text(svg, encoding="utf-8")
    diagram = Diagram(
        image_url=f"/media/{name}", source="generated", regions=regions, concept_id=concept_id
    )
    db.add(diagram)
    await db.commit()
    return diagram


async def ask_about_region(diagram: Diagram, region_label: str, question: str, context: str = "") -> str:
    """Text-only call grounded in the cached region description."""
    region = next(
        (r for r in (diagram.regions or []) if r["label"].lower() == region_label.lower()), None
    )
    if region is None:
        raise ValueError(f"No region labeled {region_label!r} on diagram {diagram.id}")
    return await call_model(
        Task.teach_concept,
        [
            {
                "role": "user",
                "content": _REGION_QA_PROMPT.format(
                    context=context or f"a {diagram.source} diagram",
                    label=region["label"],
                    description=region["description"],
                    question=question,
                ),
            }
        ],
    )


async def describe_crop(db: AsyncSession, diagram: Diagram, bbox: list[float]) -> tuple[str, bool]:
    """Send the selected pixels and cache the resulting description."""
    rounded = _round_bbox(bbox)
    # Keep small selections at their original resolution if cache rounding
    # would turn them into a zero-size or out-of-image rectangle.
    x, y, w, h = rounded
    selection = rounded if x < 1 and y < 1 and w > 0 and h > 0 else bbox
    key = crop_cache_key(diagram.id, selection)
    cached = await db.get(CropCache, key)
    if cached is not None:
        return cached.description, True

    source, is_svg = await _read_diagram(diagram.image_url)
    cropped = await run_in_threadpool(crop_png, source, selection, is_svg=is_svg)
    description = await call_model_vision(
        Task.diagram_segment, _CROP_PROMPT, image_bytes=cropped, mime_type="image/png",
    )
    written = await db.scalar(
        insert(CropCache)
        .values(cache_key=key, diagram_id=diagram.id, bbox=selection, description=description)
        .on_conflict_do_nothing(index_elements=[CropCache.cache_key])
        .returning(CropCache.cache_key)
    )
    await db.commit()
    if written is None:
        cached = await db.get(CropCache, key)
        if cached is not None:
            return cached.description, True
    return description, False
