# 🔬 Multi-Agent Research Assistant

---

## 📸 Live Demo

| Version | Link | Hosting |
|---|---|---|
| 🌐 **Web app** (custom UI + live agent progress) | [dounia4112.github.io/Multi-Agent-Research-Assistant](https://dounia4112.github.io/Multi-Agent-Research-Assistant/) | GitHub Pages → API on Render |
| ⚡ **Web app + REST API** | [multi-agent-research-assistant-7biy.onrender.com](https://multi-agent-research-assistant-7biy.onrender.com/) · [API docs](https://multi-agent-research-assistant-7biy.onrender.com/docs) | Render |
| 📊 **Streamlit version** | [Open the Streamlit app](https://multi-agent-research-assistant-bnmn7379dpzcaq8fdi5d3q.streamlit.app/) | Streamlit Community Cloud |

Every report is stored with its creation date in a Postgres database hosted on [Neon](https://neon.tech).

> Hosted on free tiers: the first request after a period of inactivity can take up to a minute while the server wakes up.


---

## 🧠 How It Works

The system uses a **LangGraph StateGraph** where 5 specialist agents share a common state object and are orchestrated by a supervisor router. No agent calls another directly, they all read from and write to the shared state, and the supervisor decides who acts next.

---

## 💡 What It Does

You type a research question. The system automatically:

1. **Plans** — breaks your question into focused search tasks
2. **Searches** — retrieves real, up-to-date web results for each task
3. **Synthesizes** — extracts and deduplicates the key facts
4. **Writes** — drafts a structured report with an executive summary, findings, and analysis
5. **Grades** — checks quality and revises if needed

The whole process takes under a minute and produces a clean Markdown report you can copy or export.

---

## 🧠 Architecture

The system is built around a **LangGraph agent graph**, 5 specialist agents share a common state and are orchestrated by a supervisor that decides who acts next. Agents never call each other directly; they only read from and write to the shared state.

```
                   ┌──────────────────────┐
                   │   Supervisor router   │
                   └──────────┬───────────┘
                              │ decides who runs next
       ┌──────────┬───────────┼───────────┬──────────┐
       ▼          ▼           ▼           ▼          ▼
   Planner   Web Searcher  Synthesizer  Writer    Grader
  (plan tasks) (search web) (merge facts)(write)   (QA)
                                                    │
                                        ┌───────────┘
                                        │ needs revision?
                                        ▼
                                     Writer  (revision)
                                        │
                                        ▼
                                  Final Report
```

| Agent | What it does |
|---|---|
| **Planner** | Breaks the query into 3–5 focused search sub-tasks |
| **Web Searcher** | Runs a real web search for each sub-task via Tavily |
| **Synthesizer** | Extracts unique factual claims from all search results |
| **Writer** | Drafts a structured Markdown report from the facts |
| **Grader** | Reviews the draft, approves it or sends it back for revision |

The two frontends connect to this pipeline differently:

- **Streamlit** calls the graph directly in Python, streams agent updates live. Used for the hosted demo on Streamlit Share.
- **FastAPI** exposes the same pipeline as a REST API with a `/research/stream` SSE endpoint, useful if you want to integrate the pipeline into another app or frontend.

Whichever frontend starts a run, it can be traced end to end in **Langfuse**: every agent step, routing decision and LLM call, plus the grader's verdict as scores (see [Observability](#-observability)).

---

## 🚀 Getting Started

### 1. Clone and install

```bash
git clone https://github.com/dounia4112/Multi-Agent-Research-Assistant.git
cd Multi-Agent-Research-Assistant
pip install -r requirements.txt
```

### 2. Add your API keys

Copy `.env.example` to `.env` and fill in:

| Variable | Required | Purpose |
|---|---|---|
| `GROQ_API_KEY` | ✅ | LLM calls ([console.groq.com](https://console.groq.com)) |
| `TAVILY_API_KEY` | ✅ | Web search ([tavily.com](https://tavily.com)) |
| `DATABASE_URL` | optional | Postgres URL to keep a history of reports (query, report, facts, grade and creation date); the table is created automatically. A `localhost` URL only works on your own machine — deployed apps need a hosted database |
| `GROQ_FAST_MODEL` / `GROQ_SMART_MODEL` | optional | Override the Groq models (defaults: `openai/gpt-oss-20b` / `openai/gpt-oss-120b`) |
| `ALLOWED_ORIGINS` | optional | Sites allowed to call the API from another domain (comma-separated). Defaults to `https://dounia4112.github.io` |
| `RATE_LIMIT_RUNS` / `RATE_LIMIT_WINDOW_SECONDS` | optional | Per-visitor rate limit (default 5 runs / 10 min) |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` | optional | Trace every run in [Langfuse](https://langfuse.com) (see [Observability](#-observability)) |
| `LANGFUSE_BASE_URL` | optional | Langfuse region or self-hosted URL (default `https://cloud.langfuse.com`) |
| `LANGFUSE_TRACING_ENVIRONMENT` | optional | Separates traces by environment, e.g. `development` / `production` |

### 3. Run

**Web app (FastAPI + custom UI):**
```bash
uvicorn main:app --reload
```
Interface at `http://127.0.0.1:8000` · Interactive API docs at `http://127.0.0.1:8000/docs`

**Streamlit:**
```bash
streamlit run frontend/streamlit.py
```

### 4. Test

The tests replace Groq and Tavily with fakes, so they need no API keys. They also never send traces to Langfuse: any Langfuse keys are ignored, and the tracing test captures spans in memory.
```bash
pip install -r requirements-dev.txt
pytest
```

---

## 🔌 API

| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Web interface |
| `POST` | `/research` | Run the pipeline, return the final report as JSON |
| `POST` | `/research/stream` | Server-Sent Events: one event per agent step; the final `done` event carries the report |
| `GET` | `/history` | Last 20 saved reports with their dates (when `DATABASE_URL` is set) |
| `GET` | `/history/{id}` | One saved report, with its creation date |
| `GET` | `/health` | Health check, including whether the database is reachable |

---

## 🔭 Observability

Every run can be traced in [Langfuse](https://langfuse.com). Set `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` (free on [Langfuse Cloud](https://cloud.langfuse.com), or [self-host it](https://langfuse.com/self-hosting)). Without them, tracing is off and nothing changes.

**Getting your keys**
1. Sign in to [Langfuse Cloud](https://cloud.langfuse.com) (EU) or [us.cloud.langfuse.com](https://us.cloud.langfuse.com) (US), and create an organization and a project.
2. In the project, open **Settings → API Keys → Create new API keys**.
3. Copy the three values into `.env` (or your host's environment variables):

| Langfuse shows | Variable |
|---|---|
| Public Key (`pk-lf-...`) | `LANGFUSE_PUBLIC_KEY` |
| Secret Key (`sk-lf-...`) — shown only once | `LANGFUSE_SECRET_KEY` |
| Host (your region, e.g. `https://cloud.langfuse.com`) | `LANGFUSE_BASE_URL` |

Run one query and the trace appears under **Tracing** in Langfuse within a few seconds.

**What gets traced**

Each research run becomes **one trace** named `research`:

| What | Where in Langfuse |
|---|---|
| Each agent step (planner, each search, synthesizer, each writer / grader pass) | A span with the step's input and output state |
| Each supervisor routing decision | A `supervisor_router` span, so you can see why the graph went where it did |
| Each LLM call | A generation with model, prompt, response, token usage and latency |
| Which frontend started the run | Trace tag: `api`, `streamlit` or `cli` |
| Grader verdict | Scores: `grade` (pass / needs_revision), `grader_score` (1–10) and `revisions` |

So you can answer questions like *which agent takes the most time or tokens*, *how often the grader asks for a revision*, and *whether a prompt change moved the average score*.

> Langfuse computes cost from its model price list. If the Groq models show tokens but no cost, add them under **Settings → Models** with Groq's per-token prices.

The code is in [`observability.py`](observability.py): a LangChain `CallbackHandler` is passed to the LangGraph run, so every node and LLM call is traced without changing the agents.

---

## ☁️ Deployment

**Web app on Render** — `render.yaml` is a ready-made blueprint:
1. On Render, choose **New → Blueprint** and select this repository.
2. Set `GROQ_API_KEY`, `TAVILY_API_KEY` and (optionally) `DATABASE_URL` when prompted. A free Postgres from [Neon](https://neon.tech) or [Supabase](https://supabase.com) works. Add `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` too if you want tracing.
3. Render runs `uvicorn main:app --host 0.0.0.0 --port $PORT`; the API serves the web page itself, so there is nothing else to deploy.
   If you create the service manually instead of from the blueprint, use exactly this start command: the port must be `$PORT`, the variable Render provides.

**Web page on GitHub Pages** (optional) — in the repository's **Settings → Pages**, deploy from the `main` branch root. When opened from `*.github.io`, `index.html` calls the Render API automatically; that site's origin must be listed in `ALLOWED_ORIGINS` (the default already allows `https://dounia4112.github.io`).

**Streamlit Community Cloud:**
1. New app → this repository → main file `frontend/streamlit.py`.
2. Under **Advanced settings → Secrets**, add the same keys:
   ```toml
   GROQ_API_KEY = "..."
   TAVILY_API_KEY = "..."
   DATABASE_URL = "..."   # optional
   LANGFUSE_PUBLIC_KEY = "..."   # optional, with LANGFUSE_SECRET_KEY and LANGFUSE_BASE_URL
   ```
