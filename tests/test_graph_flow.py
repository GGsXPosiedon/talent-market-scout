from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from langchain_core.messages import AIMessage
from langgraph.types import Command

from app import graph as graph_module
from app import jobs
from app.schemas import HiringRequest, IntakeResult, MarketAnalysis, SearchPlan, SkillsBatch


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeToolBoundModel:
    def invoke(self, _messages):
        return AIMessage(content="", tool_calls=[{
            "name": "search_jobs",
            "args": {"title_queries": ["Software Engineer"], "page": 9},
            "id": "test-tool-call",
        }])


class FakeStructuredModel:
    def __init__(self, parent, schema):
        self.parent = parent
        self.schema = schema

    def invoke(self, _messages):
        if self.schema is IntakeResult:
            self.parent.intake_calls += 1
            if self.parent.intake_calls == 1:
                return IntakeResult(
                    request=HiringRequest(role="Engineer", location="Texas"),
                    is_clear=False,
                    questions=["Which engineering role?", "Which Texas city or region?"],
                    reason="The role and geography are broad.",
                )
            return IntakeResult(
                request=HiringRequest(role="Software Engineer", location="Austin, Texas"),
                is_clear=True,
                questions=[],
                reason="The role and location are specific enough.",
            )
        if self.schema is SearchPlan:
            return SearchPlan(
                title_queries=["Software Engineer"],
                location="Austin, Texas",
                country_code="us",
                date_window_days=30,
                rationale="Specific software engineering search for Austin.",
            )
        if self.schema is SkillsBatch:
            return SkillsBatch(postings=[])
        if self.schema is MarketAnalysis:
            return MarketAnalysis(
                market_narrative="The snapshot shows current job ads. Treat it as a directional sample.",
                outlook="Competitive",
                outlook_reason="The sample is not enough to infer candidate supply or time-to-fill.",
                outlook_confidence="Low",
            )
        raise AssertionError(f"Unexpected structured schema: {self.schema}")


class FakeModel:
    def __init__(self):
        self.intake_calls = 0

    def with_structured_output(self, schema):
        return FakeStructuredModel(self, schema)

    def bind_tools(self, _tools, **_kwargs):
        return FakeToolBoundModel()


class GraphFlowTests(unittest.TestCase):
    def test_clear_request_skips_clarification_pause_without_live_api(self):
        temp_dir = tempfile.TemporaryDirectory(dir="work")
        self.addCleanup(temp_dir.cleanup)
        old_cache_path, old_usage_path = jobs.CACHE_PATH, jobs.CACHE_USAGE_PATH
        jobs.CACHE_PATH = Path(temp_dir.name) / "cache.json"
        jobs.CACHE_USAGE_PATH = Path(temp_dir.name) / "usage.json"
        self.addCleanup(setattr, jobs, "CACHE_PATH", old_cache_path)
        self.addCleanup(setattr, jobs, "CACHE_USAGE_PATH", old_usage_path)

        created = datetime.now(timezone.utc).isoformat()
        payload = {"count": 20, "results": [{
            "id": f"clear-test-{index}",
            "title": "Software Engineer",
            "description": "Build software systems.",
            "company": {"display_name": f"Example {index % 3}"},
            "location": {"display_name": "Austin, Texas"},
            "redirect_url": f"https://example.test/jobs/clear-{index}",
            "created": created,
            "salary_is_predicted": "0",
        } for index in range(20)]}

        fake_model = FakeModel()
        # The fake's second intake response represents a clear, specific request.
        fake_model.intake_calls = 1
        env = patch.dict(os.environ, {
            "ADZUNA_APP_ID": "test-app",
            "ADZUNA_APP_KEY": "test-key",
            "ADZUNA_TOTAL_CALL_BUDGET": "2",
            "ADZUNA_CACHE_TTL_SECONDS": "21600",
        })
        env.start()
        self.addCleanup(env.stop)

        with patch.object(graph_module, "make_model", return_value=fake_model), \
             patch.object(jobs.requests, "get", return_value=FakeResponse(payload)) as request:
            graph = graph_module.build_graph()
            completed = graph.invoke(
                {"original_request": "Software Engineer, Austin, Texas"},
                {"configurable": {"thread_id": "clear-request-test"}},
            )

        self.assertNotIn("__interrupt__", completed)
        self.assertIn("brief", completed)
        self.assertEqual(completed["request"]["role"], "Software Engineer")
        self.assertEqual(completed["analysis"]["posting_count"], 20)
        self.assertEqual(completed["api_calls_used"], 1)
        self.assertEqual(request.call_count, 1)

    def test_ambiguous_request_pauses_then_resumes_same_thread_without_live_api(self):
        temp_dir = tempfile.TemporaryDirectory(dir="work")
        self.addCleanup(temp_dir.cleanup)
        old_cache_path, old_usage_path = jobs.CACHE_PATH, jobs.CACHE_USAGE_PATH
        jobs.CACHE_PATH = Path(temp_dir.name) / "cache.json"
        jobs.CACHE_USAGE_PATH = Path(temp_dir.name) / "usage.json"
        self.addCleanup(setattr, jobs, "CACHE_PATH", old_cache_path)
        self.addCleanup(setattr, jobs, "CACHE_USAGE_PATH", old_usage_path)

        created = datetime.now(timezone.utc).isoformat()
        payload = {"count": 20, "results": [{
            "id": f"test-{index}",
            "title": "Software Engineer",
            "description": "Build software systems.",
            "company": {"display_name": f"Example {index % 3}"},
            "location": {"display_name": "Austin, Texas"},
            "redirect_url": f"https://example.test/jobs/{index}",
            "created": created,
            "salary_is_predicted": "0",
        } for index in range(20)]}

        fake_model = FakeModel()
        env = patch.dict(os.environ, {
            "ADZUNA_APP_ID": "test-app",
            "ADZUNA_APP_KEY": "test-key",
            "ADZUNA_TOTAL_CALL_BUDGET": "2",
            "ADZUNA_CACHE_TTL_SECONDS": "21600",
        })
        env.start()
        self.addCleanup(env.stop)

        with patch.object(graph_module, "make_model", return_value=fake_model), \
             patch.object(jobs.requests, "get", return_value=FakeResponse(payload)) as request:
            graph = graph_module.build_graph()
            config = {"configurable": {"thread_id": "same-thread-test"}}
            paused = graph.invoke({"original_request": "Engineer, Texas"}, config)
            self.assertTrue(paused.get("__interrupt__"))

            completed = graph.invoke(Command(resume="Software Engineer, Austin, Texas"), config)

        self.assertIn("brief", completed)
        self.assertEqual(completed["request"]["role"], "Software Engineer")
        self.assertEqual(
            completed["analysis"]["posting_count"],
            20,
            msg=f"error={completed.get('error')}; notes={completed.get('search_notes')}; postings={len(completed.get('postings', []))}; API calls={request.call_count}",
        )
        self.assertEqual(completed["api_calls_used"], 1)
        self.assertEqual(request.call_count, 1)
        self.assertIn("/search/1", request.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
