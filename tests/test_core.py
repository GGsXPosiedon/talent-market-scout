from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import jobs
from app.analysis import _salary_stats, canonical_skill
from app.graph import _dedupe, _route_after_fetch, _title_is_relevant


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeErrorResponse:
    status_code = 429


class SearchToolTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(dir="work")
        self.addCleanup(self.temp_dir.cleanup)
        self.old_cache_path = jobs.CACHE_PATH
        self.old_usage_path = jobs.CACHE_USAGE_PATH
        jobs.CACHE_PATH = Path(self.temp_dir.name) / "adzuna_cache.json"
        jobs.CACHE_USAGE_PATH = Path(self.temp_dir.name) / "adzuna_usage.json"
        self.addCleanup(setattr, jobs, "CACHE_PATH", self.old_cache_path)
        self.addCleanup(setattr, jobs, "CACHE_USAGE_PATH", self.old_usage_path)
        self.env = patch.dict(os.environ, {
            "ADZUNA_APP_ID": "test-app",
            "ADZUNA_APP_KEY": "test-key",
            "ADZUNA_TOTAL_CALL_BUDGET": "2",
            "ADZUNA_CACHE_TTL_SECONDS": "21600",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_search_caches_success_and_cache_hit_costs_zero_calls(self):
        payload = {"count": 1, "results": [{
            "id": 123,
            "title": "Data Analyst",
            "description": "SQL",
            "company": {"display_name": "Example Co"},
            "location": {"display_name": "Bengaluru"},
            "redirect_url": "https://example.test/job/123",
            "salary_min": 100,
            "salary_max": 150,
            "salary_is_predicted": "0",
        }]}
        args = {"title_queries": ["Data Analyst"], "location": "Bengaluru", "country_code": "in"}
        with patch.object(jobs.requests, "get", return_value=FakeResponse(payload)) as request:
            first = jobs.search_jobs.invoke(args)
            second = jobs.search_jobs.invoke(args)

        self.assertEqual(request.call_count, 1)
        self.assertEqual(first["api_calls_used"], 1)
        self.assertFalse(first["cache_hit"])
        self.assertTrue(second["cache_hit"])
        self.assertEqual(second["api_calls_used"], 0)
        self.assertEqual(second["jobs"][0]["salary_currency"], "INR")
        self.assertEqual(json.loads(jobs.CACHE_USAGE_PATH.read_text())["calls_used"], 1)

    def test_total_budget_blocks_new_http_call(self):
        os.environ["ADZUNA_TOTAL_CALL_BUDGET"] = "1"
        payload = {"count": 0, "results": []}
        with patch.object(jobs.requests, "get", return_value=FakeResponse(payload)) as request:
            first = jobs.search_jobs.invoke({"title_queries": ["Analyst"], "location": "Pune", "country_code": "in"})
            second = jobs.search_jobs.invoke({"title_queries": ["Designer"], "location": "Pune", "country_code": "in"})

        self.assertEqual(request.call_count, 1)
        self.assertEqual(first["api_calls_used"], 1)
        self.assertEqual(second["api_calls_used"], 0)
        self.assertTrue(second["stop_search"])

    def test_rate_limit_error_counts_as_one_attempt_and_stops_broadening(self):
        error = jobs.requests.HTTPError(response=FakeErrorResponse())
        with patch.object(jobs.requests, "get", side_effect=error) as request:
            result = jobs.search_jobs.invoke({"title_queries": ["Analyst"], "location": "Pune", "country_code": "in"})

        self.assertEqual(request.call_count, 1)
        self.assertEqual(result["api_calls_used"], 1)
        self.assertTrue(result["stop_search"])


class AnalysisAndRoutingTests(unittest.TestCase):
    def test_salary_stats_only_compare_known_periods_and_non_predicted_pay(self):
        postings = [
            {"salary_min": 100000, "salary_max": 120000, "salary_currency": "USD", "salary_period": "year", "salary_is_predicted": False, "url": "a"},
            {"salary_min": 10000, "salary_max": 12000, "salary_currency": "USD", "salary_period": "month", "salary_is_predicted": False, "url": "b"},
            {"salary_min": 90000, "salary_max": 110000, "salary_currency": "USD", "salary_period": "year", "salary_is_predicted": True, "url": "c"},
            {"salary_min": 50000, "salary_max": 60000, "salary_currency": "USD", "salary_is_predicted": False, "url": "d"},
        ]
        result = _salary_stats(postings)
        self.assertEqual(result["comparable_count"], 2)
        self.assertEqual(result["currency"], "USD")
        self.assertEqual(result["predicted_count"], 1)
        self.assertEqual(result["disclosed_count"], 3)
        self.assertEqual(canonical_skill("Postgres"), "PostgreSQL")

    def test_title_relevance_dedupe_and_budget_routing(self):
        self.assertTrue(_title_is_relevant("Senior Data Analysts", ["Data Analyst"]))
        self.assertFalse(_title_is_relevant("Data Scientist", ["Data Analyst"]))
        self.assertEqual(len(_dedupe([{"id": "1"}], [{"id": "1"}, {"id": "2"}])), 2)
        self.assertEqual(_route_after_fetch({"postings": [], "search_attempt": 0, "api_calls_used": 3}), "analyze")


class SampleArtifactTests(unittest.TestCase):
    def test_required_samples_are_structured_and_traceable(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("clear_request", "ambiguous_request"):
            with self.subTest(sample=name):
                data = json.loads((root / "samples" / f"{name}.json").read_text(encoding="utf-8"))
                brief = data["brief"]
                self.assertTrue(brief["role"])
                self.assertTrue(brief["location"])
                self.assertTrue(brief["summary"])
                self.assertTrue(brief["insights"])
                self.assertTrue(brief["recommendations"]["suggested_job_title"])
                self.assertIn(brief["hiring_outlook"], {"Favourable", "Competitive", "Hard to fill"})
                self.assertTrue(any(i["source_posting_urls"] for i in brief["insights"]))
                self.assertTrue((root / "samples" / f"{name}.md").read_text(encoding="utf-8").startswith("# Talent Market Brief"))
        ambiguous = json.loads((root / "samples" / "ambiguous_request.json").read_text(encoding="utf-8"))
        self.assertTrue(ambiguous["clarification_questions"])
        self.assertTrue(ambiguous["clarification_answers"])


if __name__ == "__main__":
    unittest.main()
