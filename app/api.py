"""HTTP API and static React host for Talent Market Scout."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from langgraph.types import Command
from pydantic import BaseModel, Field

from app.graph import build_graph, new_thread_id


class ScoutRequest(BaseModel):
    request: str = Field(min_length=1, max_length=3000)
    use_cache: bool = True


class ClarificationAnswer(BaseModel):
    answer: str = Field(min_length=1, max_length=3000)


app = FastAPI(title="Talent Market Scout", docs_url=None, redoc_url=None)
graph = build_graph()


def _interrupt_payload(result: dict[str, Any]) -> dict[str, Any] | None:
    interrupts = result.get("__interrupt__", [])
    if not interrupts:
        return None
    value = getattr(interrupts[0], "value", interrupts[0])
    if not isinstance(value, dict):
        return {"questions": [], "why": "Please clarify the hiring request."}
    return {
        "questions": value.get("questions", [])[:3],
        "why": value.get("why", "Please clarify the hiring request."),
    }


def _response(result: dict[str, Any], thread_id: str, request_text: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"thread_id": thread_id}
    if request_text is not None:
        payload["request_text"] = request_text
    payload["pause"] = _interrupt_payload(result)
    payload["brief"] = result.get("brief")
    payload["markdown"] = result.get("brief_markdown")
    payload["error"] = result.get("error")
    return payload


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/scout")
def scout(body: ScoutRequest) -> dict[str, Any]:
    request_text = body.request.strip()
    if not request_text:
        raise HTTPException(status_code=422, detail="Enter a role and location before searching.")
    thread_id = new_thread_id()
    config = {"configurable": {"thread_id": thread_id}}
    try:
        result = graph.invoke(
            {"original_request": request_text, "use_cache": body.use_cache},
            config,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"The agent could not start this search ({type(exc).__name__}).") from None
    return _response(result, thread_id, request_text)


@app.post("/api/scout/{thread_id}/resume")
def resume(thread_id: str, body: ClarificationAnswer) -> dict[str, Any]:
    try:
        thread_id = str(UUID(thread_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="This clarification session was not found. Start a new search.") from None
    config = {"configurable": {"thread_id": thread_id}}
    try:
        snapshot = graph.get_state(config)
    except Exception:
        raise HTTPException(status_code=404, detail="This clarification session has expired. Start a new search.") from None
    if not snapshot.values:
        raise HTTPException(status_code=404, detail="This clarification session has expired. Start a new search.")
    if not any(getattr(task, "interrupts", ()) for task in snapshot.tasks):
        raise HTTPException(status_code=409, detail="This search is not waiting for clarification. Start a new search.")
    try:
        result = graph.invoke(Command(resume=body.answer.strip()), config)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"The agent could not resume this search ({type(exc).__name__}).") from None
    return _response(result, thread_id)


FRONTEND_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if (FRONTEND_DIST / "index.html").exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
