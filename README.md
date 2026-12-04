# Edumind — AI Teaching Operating System

EduMind is an adaptive AI tutor for any subject. It builds a concept map,
teaches structured lessons, tracks misconceptions, and schedules spaced
revision. A versioned learner twin carries that evidence across sessions.

Built for the AI for X Hackathon (industry: Education). Full deliverables
pack includes the [project guide](docs/EduMind_Project_Guide.pdf),
[slide deck](EduMind_PPT.pdf), and [demo notes](docs/HACKATHON_DELIVERABLES.md).

```
Repo:   https://github.com/mihirkhanna17/EduMind-AI
Stack:  Next.js 16 (frontend)  +  FastAPI / LangGraph (backend)  +  Postgres 16 / pgvector (state)
Models: Gemini 3.5 Flash-Lite by default, routed by task
```

---

## Table of contents

1. [What it does](#what-it-does)
2. [Architecture](#architecture)
3. [Repository layout](#repository-layout)
4. [Data model](#data-model)
5. [Model routing (cost control)](#model-routing-cost-control)
6. [API surface](#api-surface)
7. [Run it locally](#run-it-locally)
8. [Configuration](#configuration)
9. [Testing](#testing)
10. [Deploying to the cloud](#deploying-to-the-cloud)
11. [Known limitations / v2 scope](#known-limitations--v2-scope)

---

## What it does

A student's journey through Edumind:

1. **Sign up → subject-adaptive onboarding.** Pick a known subject (CS,
   Physics have hand-built templates) or type any other subject — a Dynamic
   Onboarding Agent generates and persists a curriculum for it on the fly.
2. **Living Knowledge Map.** A custom-built infinite canvas (pan/zoom, bezier
   edges, minimap, focus mode — no React Flow) shows every concept, colored by
   mastery, ringed by confidence.
3. **Diagnostic assessment.** Adaptive quiz; MCQs grade deterministically
   (free), short answers are graded by an LLM that names the *reasoning
   error*, not just "wrong." Confidence updates via EWMA.
4. **Adaptive lessons and chat.** The teaching planner uses the learner's
   goals, preferences, knowledge, and conversation to choose an approach.
   The teaching agent writes the lesson or follow-up from that plan.
5. **Visual-Need Agent.** A dedicated, cached-per-concept agent independently
   decides whether an image, a simulation, both, or neither would help —
   diagrams are auto-fetched (SerpAPI) and inserted inline; simulations
   (p5/matter/d3/three, chosen per concept) run sandboxed in an `iframe
   srcdoc`.
6. **Diagrams and branching.** Upload, search for, or generate a diagram.
   Click a labeled region or drag a crop to ask about the selected area.
   Open a separate thread from selected text in a lesson or tutor reply, a
   diagram answer, or a new topic question.
7. **Revision.** An SM-2 variant (easiness = retention_score) surfaces exactly
   what's decaying — pure logic, zero LLM calls.
8. **Digital twin.** At session end, one batched call synthesizes a versioned
   cognitive/behavioral profile; the dashboard shows a radar chart, an open
   misconception ledger, and a diff against the previous snapshot.
9. **Optional course material.** Add PDF, PPT, or PPTX files during onboarding
   to build the initial map from them, or add material to an existing subject.
   Grounded lessons include page and slide citations that open the in-app
   reader. Ask about the whole page, select a passage, or draw a crop.

## Architecture

Edumind is layered like an operating system: a presentation layer, an
orchestration kernel, a pool of specialized agent "processes," a
cost-governing model router (the scheduler), and a persistent state layer.

```
┌─────────────────────────────── Presentation — Next.js 16 / TypeScript ───────────────────────────────┐
│  Learn Workspace (lesson · chat · branches)   Knowledge Map (custom canvas)   Twin Dashboard            │
└───────────────────────────────────────────────┬──────────────────────────────────────────────────────┘
                                                  │ REST + SSE
┌─────────────────────────────── Orchestration Kernel — FastAPI + LangGraph ───────────────────────────┐
│  StateGraph over a shared EdumindState, checkpointed per thread_id                                     │
│                                                                                                          │
│   ┌────────┐                                                                                            │
│   │ Router │ classifies intent → conditional edge dispatches to exactly one agent                       │
│   └───┬────┘                                                                                            │
│       ├─ teach ──────► Teaching ──► Misconception                                                        │
│       ├─ assess ─────► Diagnostic ─► Misconception                                                       │
│       ├─ branch ─────► Branch (forks checkpoint → new thread_id)                                         │
│       ├─ diagram ────► Image                                                                             │
│       ├─ simulate ───► Simulation                                                                        │
│       ├─ revise ─────► Revision (pure logic, SM-2)                                                       │
│       └─ end_session ► Twin Updater (1 batched call)                                                     │
└───────────────────────────────────────────────┬──────────────────────────────────────────────────────┘
                                                  │ every model call declares a Task
┌─────────────────────────── Model Router — app/models/router.py (single choke point) ─────────────────┐
│  Intent, assessment, teaching, onboarding, visual tools, and twin summaries                              │
│  Each declares a Task. The router uses the configured Gemini model.                                       │
└───────────────────────────────────────────────┬──────────────────────────────────────────────────────┘
                                                  │
┌─────────────────────────────── State Layer — Postgres 16 + pgvector (Docker, :5433) ─────────────────┐
│  learner model (concepts, mastery, misconceptions)  │  content (lessons, branches, diagrams, sims)     │
│  versioned twin snapshots                            │  caches (response, simulation, crop, vector)     │
└──────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

**Principles that make this an OS, not a chatbot:**

- **Single kernel.** Every turn enters one LangGraph `StateGraph`; the Router
  node classifies intent and a conditional edge dispatches to exactly one
  agent — the same way an OS scheduler dispatches to a process.
- **Model routing is a hard architectural boundary.** No feature code calls a
  model directly — it declares a `Task`; `app/models/router.py` decides which
  Gemini model serves each task.
- **Persistent state is the product.** The learner model, misconception
  ledger, and versioned twin snapshots live in Postgres — the intelligence is
  in accumulated state, not any single prompt.
  ​- **Branch = process fork.** A side-question forks the LangGraph checkpoint
  into a new `thread_id`, with separate history in the live process.
- **Cache before compute.** Diagram regions/crops, simulations, and
  matching material-free lessons can be served from cache.

A full sequence diagram of a single "teach me this" request (state read → RAG
retrieve → cache check → model call → state write → cache write) is in
[docs/HACKATHON_DELIVERABLES.md § 6](docs/HACKATHON_DELIVERABLES.md#6-data-flow-diagram).

## Repository layout

```
EduMind/
├── backend/
│   ├── app/
│   │   ├── main.py                 FastAPI app, CORS, router mounting
│   │   ├── config.py                pydantic-settings (.env)
│   │   ├── db.py                    async SQLAlchemy engine/session
│   │   ├── schemas.py               Pydantic request/response models
│   │   ├── graph/
│   │   │   ├── graph.py             LangGraph StateGraph wiring (nodes + edges)
│   │   │   ├── nodes.py             router/diagnostic/teaching/branch/image/
│   │   │   │                        simulation/misconception/revision/twin_updater
│   │   │   └── state.py             shared EdumindState
│   │   ├── models/
│   │   │   ├── router.py            model gateway (Task → Gemini)
│   │   │   └── tables.py            SQLAlchemy ORM models
│   │   ├── services/                 business logic per domain (one file per
│   │   │                             concern: teaching, assessment, branching,
│   │   │                             images, simulations, revision, twin,
│   │   │                             onboarding, documents/RAG, response cache)
│   │   └── api/                      FastAPI routers — one per resource
│   │       (auth, onboarding, graph, teach, assessment, branches, images,
│   │        simulations, revision, twin, sessions, profile, documents)
│   ├── alembic/                      migrations
│   ├── tests/                        pytest suite (async, real Postgres)
│   ├── conftest.py                   Windows event-loop policy for tests
│   ├── run.py                        ★ backend entry point — use this, not `uvicorn` CLI
│   └── .env.example
├── frontend/
│   ├── app/                          Next.js App Router pages: /, /onboarding,
│   │                                 /learn, /dashboard, /profile
│   ├── components/                   LessonPanel, AssessmentPanel, SidePanel,
│   │                                 BranchMain, DiagramViewer, canvas/ (custom
│   │                                 infinite-canvas knowledge map)
│   └── lib/                          API client, markdown/KaTeX rendering
├── docs/
│   ├── HACKATHON_DELIVERABLES.md     architecture diagrams, workflow/decision
│   │                                 maps, model design, demo script
│   └── DEPLOYMENT.md                 free-tier cloud deploy (Vercel/Netlify + Render + Neon)
├── docker-compose.yml                Postgres+pgvector (and optional Redis)
├── netlify.toml / render.yaml        cloud deploy configs
└── README.md                         this file
```

## Data model

The tables in Postgres (pgvector extension enabled), created/migrated via
Alembic:

| Table | Purpose |
|---|---|
| `users`, `learner_profiles` | accounts + onboarding preferences |
| `concepts`, `learner_concept_state` | the concept graph + per-user mastery/confidence/misconceptions |
| `sessions` | learning session boundaries (drives twin batching) |
| `lesson_blocks` | streamed lesson content, with source references |
| `branches` | forked side-quest threads (nullable `parent_block_id` + `concept_id` → free-form "new chat" under a topic) |
| `documents`, `document_chunks` | subject-scoped PDF and PowerPoint excerpts with page or slide provenance, retrieved by Postgres full-text search |
| `concept_materials` | links topics to the excerpts that support them |
| `diagrams`, `crop_cache` | fetched/generated/uploaded images, segmented regions, hashed-crop Q&A cache |
| `simulation_cache` | generated p5/matter/d3/three code, cached per concept+cohort |
| `twin_snapshots` | versioned digital-twin profiles (for the diff view) |
| `subject_templates` | built-in + dynamically-generated curricula per subject |

## Model routing (cost control)

Model calls go through the shared task router. All tasks use
`GEMINI_MODEL`, which defaults to `gemini-3.5-flash-lite`. Objective grading,
prerequisite ordering, and review scheduling run locally. [Model router](backend/app/models/router.py)

| Task | When it runs |
|---|---|
| `classify_intent` | free-form chat |
| `plan_teaching` | personalized lesson and follow-up plans |
| `generate_quiz` and `grade_answer` | question generation and free-text grading |
| `classify_visual` and `track_misconception` | visual suggestions and reasoning-error checks |
| `teach_concept` | lessons, chat, branches, and diagram questions |
| `generate_diagram` and `generate_simulation` | generated schematics and interactive simulations |
| `onboard_dynamic` | new subjects and course-material roadmaps |
| `twin_summarize` | the batched learner summary |
| `diagram_segment` | image region detection and selected crop analysis |

Lessons and simulations use section markers. Generated diagrams use structured
JSON with an SVG and its labeled regions.

## API surface

FastAPI routers, one per resource (`backend/app/api/`):

| Router | Endpoints |
|---|---|
| `auth` | `POST /signup`, `POST /login` |
| `onboarding` | `GET /subjects`, `GET /questions`, `POST /complete` |
| `graph` | `GET /plan`, `POST /concepts`, `GET /graph` |
| `teach` | `GET /lessons`, `GET /stream` (SSE) |
| `assessment` | `POST /start`, `POST /answer` |
| `branches` | `POST /`, `GET /`, `GET /concept/{id}`, `GET /{id}/history`, `POST /{id}/message`, `DELETE /{id}` |
| `images` | `POST /upload`, `POST /fetch`, `POST /generate`, `GET /concept/{id}`, `GET /{id}`, `POST /{id}/ask`, `POST /{id}/crop` |
| `simulations` | `GET /cached`, `POST /` |
| `revision` | `GET /due`, `POST /review` |
| `twin` | `POST /{user_id}/snapshot`, `GET /{user_id}`, `GET /{user_id}/history`, `GET /{user_id}/diff` |
| `sessions` | `GET /`, `POST /start`, `POST /{id}/end` |
| `profile` | `GET /{user_id}`, `PUT /{user_id}` |
| `documents` | `GET /` (saved materials), `POST /roadmap`, `POST /upload`, `GET /search` |

Interactive docs at `http://localhost:8000/docs` once the backend is running.

## Run it locally

Prerequisites: **Docker Desktop** (running), **Python 3.13**, **Node 20+**.

```powershell
# 0. clone & enter
git clone https://github.com/mihirkhanna17/EduMind-AI.git
cd EduMind-AI

# 1. database (Postgres 16 + pgvector, port 5433)
docker compose up -d postgres

# 2. backend
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env        # then edit .env — set GEMINI_API_KEY
.venv\Scripts\alembic upgrade head
.venv\Scripts\python run.py   # ★ use run.py, NOT `uvicorn` CLI directly

# 3. frontend (separate terminal)
cd frontend
npm install
npm run dev                   # http://localhost:3000
```

Backend serves on `http://localhost:8000` (docs at `/docs`, health at
`/health`). Frontend serves on `http://localhost:3000` and calls the backend
via `NEXT_PUBLIC_API_URL` (defaults to `localhost:8000` in dev).

> **Why `run.py` and not `python -m uvicorn`?** On Windows, `psycopg`'s async
> driver breaks under the default `ProactorEventLoop`. `run.py` sets
> `WindowsSelectorEventLoopPolicy` before starting the server and owns the
> event loop itself; `conftest.py` applies the same policy for the test
> suite. Starting the backend any other way on Windows will surface
> intermittent DB errors.

## Configuration

All backend config lives in `backend/.env` (copy from `.env.example`):

| Variable | Required | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | **yes** | Gemini API key used for lessons, roadmaps, and other AI features |
| `GEMINI_MODEL` | optional | defaults to `gemini-3.5-flash-lite` |
| `DATABASE_URL` | yes (has a working default) | `postgresql+psycopg://edumind:edumind@localhost:5433/edumind` for the Docker Postgres above |
| `SERPAPI_KEY` | optional | preferred image-search provider (Google Images via SerpAPI, free tier ~100 searches/mo) |
| `IMAGE_SEARCH_API_KEY` / `IMAGE_SEARCH_CX` | optional | fallback: Google Programmable Search Engine |
| `REDIS_URL` | optional | leave empty — session state falls back to in-memory; only needed for multi-process deploys |

Without any image-search key configured, `/images/fetch` returns 503 —
everything else (upload, and the model-drawn SVG generation path) still works
fully.

## Study from course materials

1. Open a subject and select **Study material** in the learning workspace.
2. Upload one or more PDF, PPT, or PPTX files. Indexed files are saved for the subject.
3. Select up to 10 saved files and click **Build study roadmap**. You can build another
   batch to add topics or sources to an existing roadmap.
4. Open a topic from the results and click **Teach from my materials**. Click the
   entries under **Course material used** to open the exact page or slide. You
   can also open the reader from **Profile ? Study material ? Read**.

Each file can be up to 20 MB. The reader can open image-only files, and adding
a text layer makes them eligible for roadmap generation. Earlier imports can
show their saved text and let you attach the original file. Apply the latest
Alembic migration before using the reader.

## Testing

```powershell
cd backend
.venv\Scripts\python -m pytest -q
```

The suite runs async against a real Postgres instance (via the Docker
container above) — no mocked DB. `conftest.py` installs the Windows
selector event-loop policy so tests match production behavior.

## Deploying to the cloud

Full step-by-step guide (Neon for Postgres, Render for the backend, Vercel or
Netlify for the frontend — all free tiers) is in
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). Short version:

1. **Neon** → new project → copy the connection string, add `+psycopg` after
   `postgresql` → this is your `DATABASE_URL`.
2. **Render** → New → Blueprint → point at this repo (reads `render.yaml`) →
   set `GEMINI_API_KEY`, `SERPAPI_KEY`, `DATABASE_URL`.
3. **Vercel** (or Netlify, via `netlify.toml`) → import repo, root directory
   `frontend`, set `NEXT_PUBLIC_API_URL` to the Render URL.
4. Back in Render, set `FRONTEND_ORIGINS` to the deployed frontend URL to
   close the CORS loop.

The backend must run as a long-lived process (not serverless) — it holds
LangGraph branch-thread checkpoints, in-flight assessment state, and streams
lessons over SSE for longer than typical serverless time limits allow.

## Known limitations / v2 scope

- **Teaching personas, exam mode, assignment mode, curiosity mode** are
  explicitly out of scope for this MVP — the graph is structured so they can
  land as new LangGraph nodes without touching existing ones.
- **Retrieval** uses Postgres full-text search. The pgvector column is reserved
  for a future embedding provider.
- **Diagram files use local disk** and may need to be recreated on hosts whose
  disks reset during redeploys. Diagram regions, lessons, and the learner twin
  live in Postgres.
