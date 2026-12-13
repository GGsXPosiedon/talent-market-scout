# Demo walkthrough (2–3 minutes)

## Before recording

1. Build the frontend with `cd frontend; npm install; npm run build`, then return to the project root and run `python -m uvicorn app.api:app --host 127.0.0.1 --port 8000`.
2. Open `http://127.0.0.1:8000` and check that the UI loads.
3. Check `.env` locally; never show it or type keys on screen.
4. Keep `cache/` so the project request counter persists. Leave “Reuse cached Adzuna results” selected unless you want a fresh search and have calls available.
5. Close unrelated tabs and keep the assessment PDF out of the recording.

## Suggested narration and flow

**0:00–0:25 — Problem and graph.** “This agent turns a hiring request into a short evidence-backed market snapshot. The LangGraph state keeps the request, clarification answers, search plan, retrieved ads, analysis, and final brief. The two routing decisions are whether the request needs clarification and whether the result count needs a bounded broadening.” Briefly show the node/edge setup in `app/graph.py`.

**0:25–1:05 — Clear request.** Enter `Data Analyst, Bengaluru` and submit. Point out the 50-ad page cap, title relevance filtering, and source-linked counts in the finished brief. Mention that salary comparisons appear only when the source gives a usable currency and pay period; otherwise the app says the evidence is insufficient.

**1:05–1:50 — Human pause.** Start another brief and enter `Engineer, Texas`. Show the clarification questions, answer `Software Engineer, Austin, Texas`, and resume. Explain that the graph resumes the same thread and then continues through planning, retrieval, analysis, and brief generation.

**1:50–2:25 — Evidence and safeguards.** Show the run notes and a source link. Point out the three-request per-run limit, local project budget, six-hour cache, and that the listing sample cannot measure candidate supply or time-to-fill.

**2:25–2:45 — Close.** Show the sample JSON/Markdown files and one-page write-up. End with the main limitation: Adzuna coverage and job-ad text vary, so the brief is directional and should be reviewed by a recruiter.

If time is short, show only one complete run and use the remaining time to explain the clarification flow from the sample artifact. Do not claim a fresh API request when the result came from cache.
