# Deploying Edumind (free tier: Vercel + Render + Neon)

The frontend lives on **Vercel** (or Netlify — both configs are in the repo);
the FastAPI backend on **Render**; Postgres (with pgvector) on **Neon**. All
three have free tiers that comfortably cover a hackathon demo. Total setup
time ≈ 10 minutes, all from dashboards.

> **Why not everything on Vercel?** Vercel runs Python only as serverless
> functions. Edumind's backend keeps live per-process state (LangGraph branch
> threads, in-flight assessments, response caches) and streams lessons for
> longer than serverless time limits allow — it needs a long-running server,
> which Render's free tier provides.

Do the steps **in order** (each one produces a value the next one needs).

---

## 1. Neon — the database (~2 min)

1. Sign in at https://neon.tech → **New project** (any name, region close to you).
2. Copy the **connection string** it shows (starts `postgresql://...neon.tech/neondb?sslmode=require`).
3. Convert it for SQLAlchemy by inserting `+psycopg` after `postgresql`:

   ```
   postgresql+psycopg://USER:PASSWORD@HOST/neondb?sslmode=require
   ```

   Keep this — it's the `DATABASE_URL` for step 2. (Migrations create the
   pgvector extension and all tables automatically on first deploy.)

## 2. Render — the backend (~4 min)

1. Sign in at https://render.com → **New +** → **Blueprint** → connect the
   GitHub repo `mihirkhanna17/EduMind-AI`. Render reads `render.yaml` and proposes the
   `edumind-api` service.
2. Fill in the requested env vars:
   - `GEMINI_API_KEY` — your Gemini API key
   - `GEMINI_MODEL` — optional override for `gemini-3.5-flash-lite`
   - `SERPAPI_KEY` — your SerpAPI key
   - `DATABASE_URL` — the `postgresql+psycopg://...` string from step 1
   - `FRONTEND_ORIGINS` — leave blank for now; filled in step 4
3. Deploy. When it turns green, note the service URL, e.g.
   `https://edumind-api.onrender.com`, and check `https://.../health` returns
   `{"status":"ok"}`.

The study-material reader renders PDFs directly. PowerPoint slide previews use
Microsoft PowerPoint on Windows or headless LibreOffice Impress available as
`soffice` on the backend host. On hosts without a slide converter, the reader
still offers extracted slide text and questions about that text.

## 3. Vercel — the frontend (~3 min)

1. Sign in at https://vercel.com → **Add New…** → **Project** → import the
   GitHub repo `mihirkhanna17/EduMind-AI`.
2. In the import screen set **Root Directory = `frontend`** (Edit → pick the
   folder). Framework auto-detects as Next.js — leave build settings alone.
3. Under **Environment Variables**, add:

   ```
   NEXT_PUBLIC_API_URL = https://edumind-api.onrender.com   ← your step-2 URL
   ```

4. Deploy. Your site gets a URL like `https://edumind-ai.vercel.app`
   (rename under Project → Settings → Domains). **This is the link you submit.**

<details>
<summary>Prefer Netlify instead? (equivalent)</summary>

Netlify → Add new site → Import from GitHub → `mihirkhanna17/EduMind-AI`. It reads
`netlify.toml` automatically (base `frontend/`, Next.js runtime). Add the same
`NEXT_PUBLIC_API_URL` env var, deploy, and use the `*.netlify.app` URL below.
</details>

## 4. Close the CORS loop (~1 min)

Back in **Render** → `edumind-api` → Environment → set

```
FRONTEND_ORIGINS = https://edumind-ai.vercel.app   ← your step-3 URL, no trailing slash
```

Save — Render redeploys automatically. Done: open the Vercel URL, sign up,
and run the full flow.

---

## Free-tier gotchas (worth knowing before the demo)

- **Render free services sleep after ~15 min idle.** The first request after a
  sleep takes ~50s to cold-start. **Open the site 2–3 minutes before your demo
  slot** so it's warm.
- **Diagram files use local disk.** On hosts with ephemeral disks, uploaded,
  generated, and downloaded images may need to be recreated after a redeploy.
  Diagram regions, lessons, branch records, and learner snapshots live in Neon.
- **SerpAPI free tier = 100 searches/month.** Fetched diagrams are cached in
  the DB, so rehearse on the same concepts you'll demo.
- Neon free tier autosuspends too, but wakes in ~1s — not noticeable.

## Redeploying after code changes

Push to `main` — both Netlify and Render auto-deploy from the repo.
