# Talent Market Scout Agent

A human-in-the-loop market research agent for turning a hiring request into a short, evidence-backed snapshot of job ads, pay disclosures, requested skills, and hiring outlook.

## Status

The MVP graph, API integration, analysis path, UI, deterministic tests, sample runs, and assessment write-up are in place. It uses Python, FastAPI, LangGraph, LangChain, Gemini, and the Adzuna job-search API. Credentials are configured locally and are never stored in source files.

## What it does

1. Reads a role and location, and asks up to three clarifying questions when the request is ambiguous.
2. Pauses with LangGraph `interrupt()` and resumes the same thread using a checkpointer.
3. Plans title variants, calls the Adzuna `search_jobs` LangChain tool, filters broad `what_or` results against the planned titles, and deduplicates returned ads.
4. Broadens the title/date search at most twice when the result count is below the configured threshold.
5. Produces a Pydantic-validated market brief as JSON and Markdown.

The graph is explicit: `intake -> (clarify) -> plan_search -> fetch_postings -> (broaden_search)* -> analyze_market -> write_brief`.

## Requirements

- Python 3.11 or newer
- Node.js 24.x LTS with npm (used for the React frontend build; tested with Node 24 and npm 11)
- A Gemini API key
- Adzuna app ID and app key

## Setup

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` and add your own credentials:

```dotenv
GOOGLE_API_KEY=...
GEMINI_MODEL=gemini-3.5-flash-lite
ADZUNA_APP_ID=...
ADZUNA_APP_KEY=...
```

Never commit `.env`. The assessment PDF must also stay out of the public repository.

## Run

```powershell
cd frontend
npm install
npm run build
cd ..
python -m uvicorn app.api:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. The development server serves the built React app and its JSON API from the same origin.

Try a clear request such as `Data Analyst, Bengaluru`, then an ambiguous one such as `Engineer, Texas` to see the clarification pause. A valid API key is required for a real market run.

## Frontend

The React/TypeScript frontend is built with Vite and Tailwind and served by FastAPI. It sends JSON requests to `POST /api/scout`; when the graph pauses for clarification, it resumes the same thread through `POST /api/scout/{thread_id}/resume`. The GSAP/WebGL Scatter List lives in `frontend/src/components/ui/scatter-list.tsx` and respects reduced-motion preferences. `frontend/components.json` keeps the shadcn-style `components/ui` convention. The Python graph and its tool integrations remain the source of market data and workflow state.

Build the frontend after changing its sources. FastAPI serves the compiled bundle from `frontend/dist` when that folder exists.

## Tests

```powershell
python -m unittest discover -s tests -v
```

The suite uses mocked Adzuna responses for the tool and graph flow; it does not call Gemini or Adzuna or consume API quota.

```powershell
cd frontend
npm run typecheck
npm run build
```

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `GOOGLE_API_KEY` | unset | Gemini API access |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Model used for intake, tool calls, skill extraction, and interpretation |
| `ADZUNA_APP_ID` | unset | Adzuna API credential |
| `ADZUNA_APP_KEY` | unset | Adzuna API credential |
| `TARGET_POSTINGS` | `60` | Target used to guide the search plan |
| `MIN_POSTINGS` | `20` | Unique-posting threshold before broadening |
| `ANALYSIS_BATCH_SIZE` | `100` | Maximum postings per skill extraction batch (capped at 200) |
| `ADZUNA_CACHE_TTL_SECONDS` | `21600` | Local cache lifetime; set to `0` to disable cache reads |
| `ADZUNA_TOTAL_CALL_BUDGET` | `20` | Persistent project-wide outbound-call limit for the configured Adzuna account |

## Evidence and limitations

- Adzuna queries request up to 50 ads per call and use `what_or` to combine close title variants. Since `what_or` matches any supplied word, the graph checks titles for relevance and reports how many ads it excluded. The result is a one-page, relevance-ranked sample, not an exhaustive census.
- Outbound Adzuna requests are capped at three per graph run (initial search plus at most two broadenings). A local persistent counter also caps this project's tracked requests at 20 by default, leaving five of the 25 pending-activation test calls for manual/demo use. HTTP errors and timeouts still consume a call; cache hits do not. The local counter starts tracking when this version runs and cannot account for calls made earlier outside it, so lower `ADZUNA_TOTAL_CALL_BUDGET` if some of the 25 calls have already been used.
- Successful search responses are cached locally for six hours by default. Use the UI checkbox to bypass the cache for a fresh search. Cache and usage files live under `cache/` and are ignored by Git. Keep this directory when restarting the app so the request budget remains in effect.
- All posting counts, employer counts, and salary disclosure shares are computed from returned ads. The JSON brief retains source posting URLs for each insight; the Markdown view shows up to five URLs per insight.
- Skills are extracted from each job description and counted once per posting; common spelling variants are merged.
- Confidence uses evidence-count thresholds: 50 or more postings is High, 15–49 is Medium, and fewer than 15 is Low. These thresholds are a practical reporting rule, not a statistical confidence interval.
- Salary statistics use employer-disclosed pay only and require compatible currency and a known pay period. Predicted salary estimates are excluded from disclosure share. The Adzuna search response does not consistently provide a period, so the app leaves salary comparisons unavailable instead of guessing.
- Listing counts are a snapshot of one API search. They do not establish candidate supply, true labor-market demand, or time-to-fill.
- In-memory checkpointing supports pause/resume while the FastAPI process stays alive. It is not durable across process restarts or shared across multiple workers.

## Project layout

```text
app/
  analysis.py   # Deterministic statistics and per-posting skill extraction
  config.py     # Local environment and model setup
  graph.py      # StateGraph, nodes, routes, checkpointer, and brief rendering
  jobs.py       # Adzuna API and LangChain tool
  schemas.py    # Typed state and Pydantic contracts
app/api.py      # FastAPI routes and static React hosting
samples/
docs/
tests/           # Deterministic unit and mocked graph-flow tests
frontend/        # React app, Tailwind styles and Vite build
```

The one-page architecture write-up is `docs/writeup.md`; `docs/demo-script.md` is a recording guide. The assessment requires a public GitHub repository and a 2–3 minute video; those need to be published/recorded separately.

