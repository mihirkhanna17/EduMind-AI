"""LangGraph nodes. Stubs are replaced phase by phase — the graph shape
stays fixed.
"""

from __future__ import annotations

import json
import re

from app.graph.state import EdumindState
from app.models.router import Task, call_model
from app.services.lesson_planning import conversation_context, planned_teaching_messages, read_learner_context

VALID_MODES = {"teach", "assess", "branch", "diagram", "revise", "end_session"}

_CLASSIFY_SYSTEM = """You classify a student's message into exactly one mode for a tutoring system.
Modes:
- teach: wants a concept explained, a lesson, or to continue learning
- assess: explicitly asks to take a quiz, a test, or a diagnostic
- branch: a side-question about something inside the current lesson ("wait, why...", "what if...")
- diagram: about an image/diagram/figure (uploading, pointing at, or asking about one)
- revise: wants to review/revise previously learned material or spaced repetition
- end_session: is done for now ("that's all", "bye", "end session")

Interpret the latest message using the prior conversation. An acknowledgment or
answer to an ordinary tutoring question should continue teaching. Route to diagram
or assessment only when the student is requesting that feature.

Reply with the mode word only, nothing else."""


_CONTINUE = re.compile(
    r"(?:yes|yep|yeah|sure|ok(?:ay)?|absolutely|please do|go on|continue|go ahead|show me)"
    r"(?:[, ]+please)?[.!?\s]*",
    re.IGNORECASE,
)


async def router_node(state: EdumindState) -> dict:
    message = state.get("user_message", "")
    history = state.get("client_history")
    if history is None:
        history = state.get("message_history", [])
    recent = conversation_context(history)
    has_context = any(turn["role"] == "bot" for turn in recent) or bool(state.get("lesson_context"))
    if has_context and _CONTINUE.fullmatch(message.strip()):
        mode = "teach"
    else:
        raw = await call_model(
            Task.classify_intent,
            [
                {"role": "system", "content": _CLASSIFY_SYSTEM},
                {"role": "user", "content": json.dumps({"conversation": recent[-4:], "latest_message": message})},
            ],
        )
        mode = raw.strip().lower().split()[0] if raw.strip() else "teach"
        if mode not in VALID_MODES:
            mode = "teach"
    return {
        "mode": mode,
        "turn_history": recent,
        "message_history": [{"role": "user", "content": message}],
    }


async def diagnostic_node(state: EdumindState) -> dict:
    response = "The Diagnostic tab is ready. Select Start diagnostic to begin the quiz."
    return {"response": response, "message_history": [{"role": "bot", "content": response}]}


async def teaching_node(state: EdumindState) -> dict:
    """Plan and teach a conversational turn, including contextual follow-ups."""
    from app.db import SessionLocal
    from app.services.teaching import lesson_sources, source_context

    learner = {"subject": state.get("current_subject")}
    sources = []
    if state.get("user_id") is not None:
        async with SessionLocal() as db:
            concept, learner = await read_learner_context(
                db, state["user_id"], state.get("current_concept_id"), state.get("current_subject"),
            )
            if concept:
                sources = await lesson_sources(db, state["user_id"], concept)

    _, messages = await planned_teaching_messages({
        "request": state.get("user_message", ""),
        "learner": learner,
        "conversation": state.get("turn_history", []),
        "current_lesson": state.get("lesson_context"),
        "course_sources": source_context(sources),
    })
    answer = await call_model(Task.teach_concept, messages)
    return {"response": answer, "message_history": [{"role": "bot", "content": answer}]}


async def image_node(state: EdumindState) -> dict:
    """Chat-classified diagram intent: the heavy lifting (upload/fetch/crop)
    happens over the /images endpoints so the canvas can render overlays;
    this node guides the student there."""
    return {
        "response": (
            "Let's look at it visually. Upload the diagram (or ask me to fetch/draw "
            "one) and it will appear on your canvas — then click any region to ask "
            "about it."
        ),
        "message_history": [{"role": "bot", "content": "[image intent → canvas]"}],
    }


async def simulation_node(state: EdumindState) -> dict:
    """Serves (or generates once) the concept's cached simulation. Triggered
    via /simulations by the frontend when the Teaching Agent flags a concept
    as better shown than described."""
    from app.db import SessionLocal
    from app.services.simulations import get_or_generate

    concept_id = state.get("current_concept_id")
    if not concept_id:
        return {"response": "Pick a concept first and I'll build a simulation for it."}
    async with SessionLocal() as db:
        row, cached = await get_or_generate(db, state["user_id"], concept_id)
    note = "(from cache)" if cached else "(freshly generated)"
    return {
        "response": f"Simulation ready {note} — opening it on your canvas.",
        "message_history": [{"role": "bot", "content": f"[simulation {row.id} ready]"}],
    }


_MISCONCEPTION_PROMPT = """A student is learning "{concept}". Below is their latest message.
Decide if it reveals a WRONG MENTAL MODEL (a misconception), not merely a question
or missing knowledge.

Student message: {message}

Return JSON only: {{"misconception": "<short description of the wrong model>" or null}}"""


async def misconception_node(state: EdumindState) -> dict:
    """Cheap-model check after every teach/assess turn; appends to
    learner_concept_state.misconceptions when a wrong mental model shows."""
    from app.db import SessionLocal
    from app.models import Concept
    from app.services.assessment import _extract_json_value, append_misconception

    concept_id = state.get("current_concept_id")
    message = state.get("user_message", "")
    if not concept_id or len(message.split()) < 4:  # too short to reveal a model
        return {}

    async with SessionLocal() as db:
        concept = await db.get(Concept, concept_id)
        if concept is None:
            return {}
        raw = await call_model(
            Task.track_misconception,
            [
                {
                    "role": "user",
                    "content": _MISCONCEPTION_PROMPT.format(
                        concept=concept.name, message=message
                    ),
                }
            ],
        )
        try:
            found = _extract_json_value(raw).get("misconception")
        except (ValueError, AttributeError, json.JSONDecodeError):
            return {}
        if found:
            await append_misconception(
                db, state["user_id"], concept.subject, concept.name, found
            )
    return {}


async def revision_node(state: EdumindState) -> dict:
    """Pure logic — surfaces due concepts from the SM-2 scheduler."""
    from app.db import SessionLocal
    from app.services.revision import due_concepts

    async with SessionLocal() as db:
        due = await due_concepts(db, state["user_id"])
    if not due:
        response = "Nothing is due for revision right now — you're all caught up."
    else:
        lines = "\n".join(
            f"- **{d['name']}** ({d['subject']}) — {d['overdue_days']} days overdue"
            for d in due[:8]
        )
        response = f"Due for revision:\n{lines}\n\nPick one and we'll run a quick review."
    return {
        "response": response,
        "message_history": [{"role": "bot", "content": response}],
    }


async def twin_updater_node(state: EdumindState) -> dict:
    """Session end via chat: one batched snapshot, same path as /sessions/end."""
    from app.db import SessionLocal
    from app.services.twin import build_snapshot

    async with SessionLocal() as db:
        snapshot = await build_snapshot(db, state["user_id"], state.get("session_id"))
    response = (
        f"Session wrapped up — your learning twin is updated to v{snapshot.version}. "
        "Check the dashboard to see how you've changed."
    )
    return {
        "response": response,
        "message_history": [{"role": "bot", "content": response}],
    }
