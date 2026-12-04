# Edumind — AI Teaching Operating System
### AI for X Hackathon — Deliverables Pack

> **Industry / X:** Education (personalized learning)
> **One line:** Not a chatbot — an AI *operating system* that continuously models a student's mind, teaches through a structured pedagogical engine, and evolves a versioned digital twin of the learner.
> **Repo:** https://github.com/mihirkhanna17/EduMind-AI

This document contains deliverables **2–6, 8, 10**. (1 = slide deck, 7 = the running app, 9 = this repo.)

---

## Table of Contents
1. [Problem Understanding](#0-problem-understanding)
2. [AI Operating System — Architecture Diagram](#2-ai-operating-system-architecture-diagram)
3. [Workflow Mapping](#3-workflow-mapping)
4. [Decision Map](#4-decision-map)
5. [AI Model Design](#5-ai-model-design)
6. [Data Flow Diagram](#6-data-flow-diagram)
7. [5-Minute Demonstration Script](#8-5-minute-demonstration-script)
8. [One-Page Executive Summary](#10-one-page-executive-summary)
9. [Scoring Map](#appendix--how-this-maps-to-the-evaluation-criteria)

---

## 0. Problem Understanding

**The workflow being disrupted: how a student actually learns a subject.**

Today a learner juggles a broken, manual pipeline of disconnected tools:

| Step | Traditional tool | What breaks |
|------|-----------------|-------------|
| Figure out what to study | Syllabus PDF, seniors' advice | No model of *this* learner's gaps |
| Learn a concept | YouTube, textbook, generic chat tutors | Stateless — forgets you between questions |
| Check understanding | Practice papers | Marks answers wrong; never explains *why* |
| Get unstuck on a sub-point | New generic chat tutors tab | Loses the thread of the main lesson |
| See a diagram | Google Images | Manual search, no connection to the lesson |
| Revise | Re-reading everything | No idea what's actually decaying |
| Track progress | Vibes | No persistent picture of growth |

**The core insight:** every existing "AI tutor" is a *stateless chatbot*. It answers the question in front of it and forgets you the moment the tab closes. Real teaching is not answering questions — it is **maintaining a continuous model of what a specific mind knows, believes (including what it believes *wrongly*), and is ready to learn next.**

Edumind reframes tutoring as an **operating system**: a persistent kernel (the digital twin) that schedules processes (lessons, assessments, revisions), manages memory (knowledge state + misconceptions), and routes model requests through a shared Gemini gateway. The student never manages any of this — the OS does.

---

## 2. AI Operating System — Architecture Diagram

Edumind is layered like an OS: a **presentation layer**, an **orchestration kernel** (LangGraph), a pool of **specialized agents** (processes), a **cost-governing model router** (scheduler), and a **persistent state layer** (memory + disk).

```mermaid
flowchart TB
    subgraph CLIENT["🖥️  Presentation Layer — Next.js / TypeScript"]
        direction LR
        UI["Learn Workspace<br/>lesson · chat · branches"]
        MAP["Living Knowledge Map<br/>custom canvas · focus mode"]
        DASH["Digital Twin Dashboard<br/>radar · ledger · diff"]
    end

    subgraph KERNEL["⚙️  Orchestration Kernel — FastAPI + LangGraph"]
        REST["REST + SSE Gateway"]
        GRAPH["StateGraph Orchestrator<br/>shared EdumindState · thread checkpointer"]
    end

    subgraph AGENTS["🤖  Agent Processes (LangGraph nodes)"]
        direction LR
        RT["Router<br/>(intent)"]
        DIAG["Diagnostic"]
        TEACH["Teaching"]
        BR["Branch"]
        IMG["Image"]
        SIM["Simulation"]
        MIS["Misconception"]
        REV["Revision<br/>(pure logic)"]
        TW["Twin Updater"]
    end

    subgraph ROUTER["💰  Model Router — the cost scheduler (single choke point)"]
        direction LR
        GEMINI["Gemini 3.5 Flash-Lite<br/>planning, text, and vision"]
    end

    subgraph STATE["🗄️  State Layer — Postgres 16 + pgvector"]
        direction LR
        LEARN[("Learner model<br/>concepts · mastery<br/>misconceptions")]
        CONTENT[("Content<br/>lessons · branches<br/>diagrams · sims")]
        TWINDB[("Twin snapshots<br/>(versioned)")]
        CACHE[("Caches<br/>response · sim<br/>crop · vector")]
    end

    EXT["🌐 SerpAPI<br/>Google Images"]

    CLIENT --> REST --> GRAPH --> RT
    RT -->|conditional edge on mode| DIAG & TEACH & BR & IMG & SIM & REV & TW
    TEACH --> MIS
    DIAG --> MIS
    DIAG & TEACH & BR & IMG & SIM & TW --> ROUTER
    IMG --> EXT
    AGENTS --> STATE
    ROUTER -.metered calls.-> STATE
```

**Architectural principles that make it an OS, not a chatbot:**

1. **Single orchestration kernel.** Every user turn enters one `StateGraph` with a shared `EdumindState`. A **Router node** classifies intent and a *conditional edge* dispatches to exactly one agent — the same way an OS scheduler dispatches to a process.
2. **Model routing is a hard architectural boundary.** No feature code ever calls a model directly. It declares a *task*; `app/models/router.py` decides which model pays. This is the cost scheduler — change one line, the whole system re-routes.
3. **Persistent state is the product.** The learner model, misconception ledger, and versioned twin snapshots live in Postgres. The intelligence is in the *accumulated state*, not any single prompt.
4. **Branch = process fork.** Side-questions fork the LangGraph checkpoint into a new `thread_id` — an independent conversation that can be resumed within the live process. No manual state-merging.

---

## 3. Workflow Mapping

### 3a. The learner workflow (end to end)

```mermaid
flowchart LR
    A["Sign up"] --> B["Subject-Adaptive<br/>Onboarding"]
    B -->|known subject| C["Seed concept graph<br/>from template"]
    B -->|any other subject| D["Dynamic Onboarding Agent<br/>generates curriculum"]
    D --> C
    C --> E["Diagnostic<br/>Assessment"]
    E -->|per-answer| F["Update confidence<br/>+ log misconceptions"]
    F --> G["Living Knowledge Map<br/>lights up"]
    G --> H["Adaptive Lesson<br/>(agent-designed structure)"]
    H --> I{"Visual-Need<br/>Agent"}
    I -->|image| J["Auto-fetch diagram<br/>(SerpAPI) inline"]
    I -->|simulation| K["Generate sandboxed<br/>p5/d3/matter/three sim"]
    H --> L["Branch off<br/>(fork thread)"]
    H --> M["Misconception<br/>Tracker"]
    G --> N["Revision Scheduler<br/>(SM-2, no LLM)"]
    H & L & E --> O["Session ends"]
    O --> P["Twin Updater<br/>1 batched snapshot"]
    P --> Q["Digital Twin<br/>Dashboard + diff"]
    Q --> G
```

### 3b. Workflow **redesign** — before vs. after AI

The heart of "AI-First Thinking": we didn't bolt a chatbot onto tutoring; we **removed the manual steps entirely**.

| Learning task | Traditional workflow (manual) | Edumind workflow (AI-driven) |
|---|---|---|
| Plan what to study | Student reads syllabus, guesses order | Deterministic plan from prerequisite graph + live mastery — "up next" is always computed |
| Learn a concept | Generic video/article for everyone | Lesson **structure itself** is designed per concept + learner (not a fixed template) |
| Decide if a visual helps | Student manually Googles | A dedicated **agent decides** image vs. simulation vs. neither, and fetches it automatically |
| Get unstuck | New tab, lose context | **Fork the thread** — explore, return, both threads preserved |
| Grade understanding | Right/wrong on a key | Short answers graded by an LLM that names the **reasoning error** |
| Know what to revise | Re-read everything | **SM-2 scheduler** surfaces only what's decaying |
| Track growth | None | **Versioned twin** with a month-over-month diff |
| Control cost | N/A | Gemini calls are centralized and reusable results are cached |

---

## 4. Decision Map

Edumind's autonomy comes from a chain of small, cheap decisions. The **Router** is the top-level dispatcher; each agent then makes local decisions. Crucially, **not every decision is an LLM call** — routing, revision, and planning are deterministic logic, which is what keeps it fast and affordable.

```mermaid
flowchart TB
    START(["Student message / action"]) --> R{"Router<br/>classify intent"}

    R -->|teach| T["Teaching Agent"]
    R -->|assess| A["Diagnostic Agent"]
    R -->|branch| B["Branch Agent<br/>fork thread"]
    R -->|diagram| I["Image Agent"]
    R -->|revise| V["Revision Scheduler"]
    R -->|end_session| E["Twin Updater"]

    T --> T1{"Uploaded material<br/>relevant? (RAG)"}
    T1 -->|yes| T2["Ground lesson in<br/>student's own notes"]
    T1 -->|no| T3["Teach from model knowledge"]
    T2 & T3 --> T4{"Visual-Need Agent:<br/>image? sim? neither?"}
    T4 -->|image| T5["Fetch real image auto"]
    T4 -->|simulation| T6["Offer 1-click sim"]
    T4 -->|neither| T7["Text + math only"]

    A --> A1{"Question type?"}
    A1 -->|MCQ| A2["Grade deterministically<br/>(no LLM — free)"]
    A1 -->|short answer| A3["LLM grade → find<br/>root-cause misconception"]
    A2 & A3 --> A4["EWMA update confidence"]

    I --> I1{"Region pre-segmented?"}
    I1 -->|yes| I2["Answer from cache<br/>(zero model calls)"]
    I1 -->|arbitrary crop| I3{"Crop hash cached?"}
    I3 -->|yes| I2
    I3 -->|no| I4["1 vision call → cache<br/>keyed by image+bbox"]

    V --> V1["SM-2 over retention_score<br/>+ last_reviewed — pure math"]
    E --> E1["1 batched summarize call<br/>→ new twin snapshot"]

    classDef free fill:#0c3,stroke:#0a2,color:#fff;
    class A2,I2,V1 free
```

**Decision-design highlights (why this is cost-smart *and* pedagogically sound):**

- **Cheap model on the hot path.** Intent classification runs on *every* message but uses the cheapest model — the expensive model only fires when we actually generate teaching.
- **Deterministic where possible.** MCQ grading, revision scheduling, and the study plan are pure logic (green nodes = zero model cost).
- **Cache before compute.** Diagram regions, crops, simulations, and near-identical lessons are all served from cache before any model is touched.
- **Independent visual judgment.** A dedicated agent decides *per concept* whether an image and/or a simulation would help — no hardcoded "if physics then diagram" rule.

---

## 5. AI Model Design

### 5a. The routing table (the "scheduler")

Every model call declares a task to the shared model gateway. The current default is Gemini 3.5 Flash-Lite for text and vision.

| Task group | Examples |
|---|---|
| Routing and curriculum | Intent classification, new subject templates, course roadmaps |
| Teaching and assessment | Teaching plan, explanation, quiz generation, short-answer grading |
| Visuals | Visual triage, diagram generation, image regions, crop explanations, simulation code |
| Progress | Misconception tracking and a batched learner twin summary |

### 5b. The agent roster (specialized "processes")

```mermaid
flowchart LR
    subgraph LLM["LLM-backed agents"]
        R["🧭 Router<br/>intent → mode"]
        D["🩺 Diagnostic<br/>adaptive quiz + grading"]
        T["📚 Teaching<br/>designs lesson structure<br/>per concept + learner"]
        B["🌿 Branch<br/>forked deep-dives"]
        IM["🖼️ Image<br/>fetch/generate/segment"]
        S["⚙️ Simulation<br/>interactive codegen"]
        M["🔍 Misconception<br/>root-cause detection"]
        TW["🧬 Twin Updater<br/>batched profile synthesis"]
        VN["👁️ Visual-Need<br/>image? sim? neither?"]
    end
    subgraph LOGIC["Deterministic agents (no LLM)"]
        RV["⏰ Revision — SM-2"]
        PL["🗺️ Planner — prereq topo-sort"]
    end
```

**Design decisions per agent worth highlighting:**

- **Teaching Agent designs the lesson, not just the content.** For each concept it *chooses* which pedagogical sections fit (intuition, worked example, common mistakes, practice…) rather than forcing a fixed 7-part template. A calculus proof and a history date get different structures.
- **Misconception Tracker finds the *why*.** Grading doesn't stop at "wrong." A prompt specifically extracts the wrong mental model ("you seem to believe big-O measures exact runtime, not growth rate") and writes it to a persistent ledger.
- **Digital Twin is a synthesis, not a log.** At session end, one batched call turns raw activity + knowledge state into a cognitive/behavioral profile, versioned so the dashboard can diff "how you've changed."
- **RAG grounds teaching in the student's own material.** Uploaded files are split into page- or slide-linked excerpts that lessons retrieve using PostgreSQL full-text search and topic links so teaching uses *your* syllabus's terminology.

### 5c. Prompt & context strategy

- **Structured-marker outputs** (`<<<section>>>`) instead of JSON for long content — robust to the unescaped quotes/newlines that break JSON parsing.
- **Streaming** via SSE for lessons (token-by-token to the UI), with replace-aware handling for reasoning models.
- **Lesson caching.** Eligible material-free lessons can be reused for the same learner and context. Saved lesson blocks can also be restored.

---

## 6. Data Flow Diagram

How a single "teach me this" request flows through the system, showing where data is read, written, cached, and metered.

```mermaid
sequenceDiagram
    autonumber
    participant U as Student (UI)
    participant API as FastAPI + LangGraph
    participant RAG as Postgres full-text search
    participant RTR as Model Router
    participant M as Gemini
    participant DB as Postgres (state)
    participant VN as Visual-Need Agent

    U->>API: GET /teach/stream (concept_id)
    API->>DB: read learner_concept_state<br/>(confidence, misconceptions, prefs)
    API->>RAG: retrieve chunks from uploaded material
    RAG-->>API: grounding context
    API->>API: check cache for an eligible material-free lesson
    alt cache miss
        API->>RTR: task = teach_concept
        RTR->>M: route → Claude-Sonnet-4.5
        M-->>API: stream lesson (SSE deltas)
        API->>DB: store lesson_blocks
        API->>API: write response cache
    else cache hit
        API-->>U: replay cached lesson
    end
    API->>VN: task = classify_visual (cached per concept)
    VN-->>API: {image?, simulation?}
    opt image helps
        API->>M: SerpAPI fetch → diagram_segment (vision, cached)
        API->>DB: store diagram + regions
        API-->>U: inline diagram (crop-and-ask ready)
    end
    U->>API: end session
    API->>RTR: task = twin_summarize (batched, 1x)
    RTR->>M: route → Claude-Sonnet-4.5
    M-->>API: cognitive + behavioral profile
    API->>DB: write twin_snapshot (version++)
    API-->>U: dashboard + diff vs. last snapshot
```

**Data-flow principles:**
- **Read state → retrieve context → check cache → (maybe) call model → write state → cache.** Every path tries to avoid the model.
- **Writes are the moat.** Each interaction enriches `learner_concept_state` and the misconception ledger — the twin gets sharper every session.
- **Metered boundary.** Only the Router crosses into paid model calls; everything else is Postgres and cache.

---

## 8. 5-Minute Demonstration Script

**Goal:** show it's an OS that *knows the student*, not a chatbot. Have the backend + frontend running and one subject pre-onboarded.

| Time | Action | What to say / what it proves |
|---|---|---|
| **0:00–0:30** | Land on the **Living Knowledge Map**. Pan/zoom, point at node colors. | "This isn't a chat window — it's a live model of what this student knows. Color = mastery, ring = confidence. It's persistent." |
| **0:30–1:15** | Run the **Diagnostic**. Answer 1 MCQ + 1 short-answer *wrong on purpose*. Show the report. | "MCQs grade instantly and free. The short answer is graded by AI that finds the **reason** I'm wrong — and logs it as a misconception. The map just recolored." |
| **1:15–2:30** | Open a concept → **Teach me this**. Show the streamed lesson; note the sections differ by topic. Watch a **diagram auto-appear** in the chat. | "The AI *designed* this lesson's structure for this concept. And a separate agent decided this topic needs a diagram — it fetched a real one from the web and segmented it. I never asked." |
| **2:30–3:15** | **Crop** part of the diagram → "Go deeper" → a **branch** opens in the left rail. Ask a follow-up. | "I can crop any part of an image and fork a deep-dive thread about just that — without losing my main lesson. The branch keeps its own discussion." |
| **3:15–4:00** | Click **Simulate** (or accept the sim suggestion). Show the sandboxed interactive sim. | "For dynamic concepts it generates a sandboxed interactive simulation — cached, so it's never regenerated for the next student." |
| **4:00–4:40** | **End session** → **Digital Twin Dashboard**. Show radar, misconception ledger, and the **diff**. | "Session over, the twin updates in one batched call. Here's my knowledge radar, my open misconceptions, and how I changed since last time." |
| **4:40–5:00** | Flash `app/models/router.py`. | "Every one of those AI calls went through this one router that sends each task to the configured Gemini model." |

**Backup if the network is flaky:** the map, cached lessons, cached simulations, revision scheduler, and twin dashboard all work without new model calls.

---

## 10. One-Page Executive Summary

### Edumind — An AI Teaching Operating System

**Problem.** Every "AI tutor" today is a stateless chatbot: it answers the question in front of it and forgets the student the instant the tab closes. Real teaching is the opposite — it requires continuously modeling what a *specific* mind knows, what it wrongly believes, and what it's ready to learn next. Students are left stitching together YouTube, generic chat tutors, practice papers, and Google Images by hand, with no system that remembers them.

**Solution.** Edumind treats tutoring as an **operating system for the learner's mind**. A persistent kernel — the student's **digital twin** — schedules the whole learning loop:

- **Subject-adaptive onboarding** seeds a personalized concept graph for *any* subject (a dynamic agent generates a curriculum for subjects it's never seen).
- **Adaptive diagnostics** map the student from day one; short answers are graded for the *reasoning error*, not just right/wrong.
- **An adaptive teaching engine** designs each lesson's structure per concept and per learner, grounds it in the student's own uploaded notes (RAG), and — via a dedicated **visual-need agent** — automatically fetches diagrams or generates interactive simulations when a topic is better *seen*.
- **Branch-based learning** forks any side-question into its own resumable thread, so students go deep without losing their place.
- **A misconception ledger and SM-2 revision scheduler** resurface exactly what's decaying.
- **A versioned digital twin** shows month-over-month growth.

**Personalization.** The planner uses the learner?s goals, knowledge, and recent questions. The tutor uses that plan to explain the topic. Multiple-choice scoring and spaced revision use deterministic rules, and the learner twin summarizes progress at session end.

**Architecture.** Next.js frontend · FastAPI + LangGraph orchestration kernel · 9 specialized agents · PostgreSQL 16 for state and full-text retrieval · SerpAPI for real diagrams · sandboxed iframes for generated simulations.

**Business impact.** One system replaces five manual tools; cost-per-student is controlled by design, not hope; and the twin creates a durable, compounding data asset that improves with every session — a moat no stateless chatbot can build.

**Status.** Working end-to-end MVP. Automated backend suite and live Gemini integration. Open source: `github.com/mihirkhanna17/EduMind-AI`.

---

## Appendix — how this maps to the evaluation criteria

| Criterion | Weight | Where we score it |
|---|---|---|
| Problem Understanding | 10% | §0 — reframes tutoring's broken manual workflow; "stateless chatbot" insight |
| Workflow Analysis | 15% | §3 — full learner workflow + explicit before/after redesign table |
| **AI-First Thinking** | **20%** | §4 decision map + §5 model design — routing, caching, deterministic-where-possible, agent specialization |
| **Technical Architecture** | **20%** | §2 architecture + §6 data flow — layered OS, LangGraph kernel, pgvector, cost boundary |
| Innovation & Creativity | 15% | Digital twin, branch-as-thread-fork, visual-need agent, crop-and-branch, adaptive lesson structure |
| Business Impact | 10% | §10 — cost-by-design + compounding data moat |
| Presentation & Demo | 10% | §8 — tight 5-min script that proves "OS, not chatbot" |
