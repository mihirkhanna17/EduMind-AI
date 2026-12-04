"""Branch-based learning over LangGraph checkpoint threads.

Opening a branch = copying the parent thread's checkpointed state into a fresh
thread_id (LangGraph's checkpointer keys state by thread, so this IS the fork —
no hand-rolled snapshots). Returning to the lesson is just the client switching
its active thread pointer back; re-entering the branch resumes its thread.
Branches nest naturally: the parent thread can itself be a branch thread.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Branch, LessonBlock, Session
from app.models.router import Task, call_model

from app.services.lesson_planning import conversation_context, planned_teaching_messages, read_learner_context


async def _teach_branch(
    db: AsyncSession, user_id: int | None, concept_id: int | None, question: str,
    history: list[dict], context: str, selected_text: str | None = None,
) -> str:
    _, learner = await read_learner_context(db, user_id, concept_id) if user_id is not None else (None, {})
    _, messages = await planned_teaching_messages({
        "request": question,
        "learner": learner,
        "conversation": conversation_context(history),
        "branch_origin": context,
        "selected_text": selected_text,
    })
    return await call_model(Task.teach_concept, messages)


async def open_branch(
    db: AsyncSession,
    graph,
    user_id: int,
    session_id: int,
    parent_block_id: int | None,
    question: str,
    parent_thread_id: str,
    concept_id: int | None = None,
    *,
    source_text: str | None = None,
    source_reply: str | None = None,
) -> dict:
    """Anchored branch (parent_block_id set) or a free-form 'new chat' under a
    concept (parent_block_id None + concept_id set)."""
    session = await db.get(Session, session_id)
    if not session or session.user_id != user_id:
        raise ValueError("Learning session not found.")
    block = None
    if parent_block_id is not None:
        block = await db.get(LessonBlock, parent_block_id)
        parent_session = await db.get(Session, block.session_id) if block else None
        if not parent_session or parent_session.user_id != user_id:
            raise ValueError(f"Lesson block {parent_block_id} not found")

    parent_cfg = {"configurable": {"thread_id": parent_thread_id}}
    parent_state = await graph.aget_state(parent_cfg)
    parent_values = dict(parent_state.values) if parent_state and parent_state.values else {}
    if parent_values.get("user_id") not in (None, user_id):
        raise ValueError("Parent conversation not found.")

    thread_id = f"branch-{uuid.uuid4().hex[:12]}"
    branch_cfg = {"configurable": {"thread_id": thread_id}}

    anchor_concept_id = block.concept_id if block else concept_id

    parent_history = list(parent_values.get("message_history") or [])
    context = source_reply or (block.content if block else parent_values.get("retrieved_context")) or ""
    answer = await _teach_branch(
        db, user_id, anchor_concept_id, question, parent_history, context, source_text,
    )
    branch_question = f'About ?{source_text}? ? {question}' if source_text else question
    seed = {
        "user_id": user_id,
        "session_id": session_id,
        "current_concept_id": anchor_concept_id,
        "mode": "branch",
        "retrieved_context": context,
        "message_history": parent_history,
    }
    await graph.aupdate_state(branch_cfg, seed, as_node="__start__")

    branch = Branch(
        parent_block_id=parent_block_id,
        concept_id=anchor_concept_id,
        question=branch_question,
        response=answer,
        thread_id=thread_id,
    )
    db.add(branch)
    await db.commit()

    await graph.aupdate_state(
        branch_cfg,
        {
            "active_branch_id": branch.id,
            "message_history": [
                {"role": "user", "content": branch_question},
                {"role": "bot", "content": answer},
            ],
        },
        as_node="__start__",
    )
    return {
        "branch_id": branch.id,
        "thread_id": thread_id,
        "question": branch_question,
        "response": answer,
    }


async def continue_branch(db: AsyncSession, graph, branch_id: int, message: str) -> dict:
    branch = await db.get(Branch, branch_id)
    if branch is None:
        raise ValueError(f"Branch {branch_id} not found")

    branch_cfg = {"configurable": {"thread_id": branch.thread_id}}
    state = await graph.aget_state(branch_cfg)
    values = dict(state.values) if state and state.values else {}

    parent_block = await db.get(LessonBlock, branch.parent_block_id) if branch.parent_block_id else None
    history = values.get("message_history") or []
    owner = values.get("user_id")
    if owner is None and parent_block:
        session = await db.get(Session, parent_block.session_id)
        owner = session.user_id if session else None
    if owner is None and branch.concept_id is not None:
        from app.models import Concept

        concept = await db.get(Concept, branch.concept_id)
        owner = concept.user_id if concept else None
    if not history:
        history = [{"role": "user", "content": branch.question}, {"role": "bot", "content": branch.response or ""}]
    context = values.get("retrieved_context") or (parent_block.content if parent_block else "")
    answer = await _teach_branch(db, owner, branch.concept_id, message, history, context)
    replay = history if not values.get("message_history") else []
    await graph.aupdate_state(
        branch_cfg,
        {
            "user_id": owner,
            "message_history": replay + [
                {"role": "user", "content": message},
                {"role": "bot", "content": answer},
            ]
        },
        as_node="__start__",
    )
    return {"branch_id": branch_id, "thread_id": branch.thread_id, "response": answer}


async def branch_history(graph, thread_id: str) -> list[dict]:
    """Full conversation of a branch thread — used when re-entering."""
    state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    if not state or not state.values:
        return []
    return list(state.values.get("message_history") or [])
