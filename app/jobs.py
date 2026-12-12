"""Adzuna search with a per-run request budget and a small local cache."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

import requests
from langchain_core.tools import tool


RESULTS_PER_PAGE = 50
CACHE_VERSION = 1
CACHE_PATH = Path(os.getenv("ADZUNA_CACHE_PATH", "cache/adzuna_cache.json"))
CACHE_USAGE_PATH = CACHE_PATH.with_name("adzuna_usage.json")
_CACHE_LOCK = threading.RLock()


def _normalize_job(job: dict[str, Any], country_code: str) -> dict[str, Any]:
    raw_location = job.get("location") or {}
    if isinstance(raw_location, dict):
        location = raw_location.get("display_name") or ", ".join(raw_location.get("area") or [])
    else:
        location = str(raw_location)
    currencies = {"us": "USD", "gb": "GBP", "in": "INR", "ca": "CAD", "au": "AUD"}
    predicted_value = str(job.get("salary_is_predicted", "0")).strip().casefold()
    return {
        "id": str(job.get("id") or job.get("redirect_url") or ""),
        "title": job.get("title") or "Untitled role",
        "company": (job.get("company") or {}).get("display_name") or "Unknown employer",
        "location": location,
        "description": job.get("description") or "",
        "url": job.get("redirect_url") or "",
        "created": job.get("created") or "",
        "salary_min": job.get("salary_min"),
        "salary_max": job.get("salary_max"),
        "salary_currency": job.get("salary_currency") or currencies.get(country_code.lower()),
        # Adzuna's public search response does not consistently include a period.
        "salary_period": job.get("salary_period"),
        "salary_is_predicted": predicted_value in {"1", "true", "yes"},
    }


def _cache_ttl() -> int:
    try:
        return max(0, int(os.getenv("ADZUNA_CACHE_TTL_SECONDS", "21600")))
    except ValueError:
        return 21600


def _cache_key(country_code: str, what_or: str, location: str, page: int, max_days_old: int) -> str:
    canonical = json.dumps({
        "country": country_code.lower(),
        "what_or": what_or.casefold(),
        "where": location.casefold(),
        "page": page,
        "max_days_old": max_days_old,
        "results_per_page": RESULTS_PER_PAGE,
        "sort_by": "relevance",
    }, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _load_cache() -> dict[str, Any]:
    try:
        payload = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        if payload.get("version") == CACHE_VERSION and isinstance(payload.get("entries"), dict):
            return payload["entries"]
    except (OSError, json.JSONDecodeError, AttributeError):
        pass
    return {}


def _read_cached(key: str, ttl: int) -> dict[str, Any] | None:
    if ttl <= 0:
        return None
    with _CACHE_LOCK:
        entry = _load_cache().get(key)
        if not isinstance(entry, dict):
            return None
        cached_at = entry.get("cached_at")
        value = entry.get("value")
        if not isinstance(cached_at, (int, float)) or not isinstance(value, dict):
            return None
        if time.time() - cached_at > ttl:
            return None
        return value


def _write_cached(key: str, value: dict[str, Any]) -> None:
    try:
        with _CACHE_LOCK:
            entries = _load_cache()
            entries[key] = {"cached_at": time.time(), "value": value}
            if len(entries) > 100:
                entries = dict(sorted(entries.items(), key=lambda item: item[1].get("cached_at", 0), reverse=True)[:100])
            CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = CACHE_PATH.with_suffix(CACHE_PATH.suffix + ".tmp")
            temporary_path.write_text(json.dumps({"version": CACHE_VERSION, "entries": entries}, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary_path, CACHE_PATH)
    except (OSError, TypeError, ValueError):
        # A cache write must never turn a successful API result into a failed run.
        return


def _reserve_total_call() -> bool:
    """Persistently reserve one outbound call, protecting the account test quota."""
    try:
        limit = max(0, int(os.getenv("ADZUNA_TOTAL_CALL_BUDGET", "20")))
    except ValueError:
        limit = 20
    with _CACHE_LOCK:
        try:
            usage = json.loads(CACHE_USAGE_PATH.read_text(encoding="utf-8"))
            used = max(0, int(usage.get("calls_used", 0)))
        except FileNotFoundError:
            used = 0
        except (OSError, json.JSONDecodeError, AttributeError, TypeError, ValueError):
            # A damaged ledger fails closed so a broken counter cannot reset the cap.
            return False
        if used >= limit:
            return False
        try:
            CACHE_USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = CACHE_USAGE_PATH.with_suffix(CACHE_USAGE_PATH.suffix + ".tmp")
            temporary_path.write_text(json.dumps({"calls_used": used + 1, "limit": limit}), encoding="utf-8")
            os.replace(temporary_path, CACHE_USAGE_PATH)
            return True
        except OSError:
            # Fail closed if the persistent allowance cannot be safely updated.
            return False


def _what_or_terms(title_queries: list[str]) -> str:
    terms = []
    seen = set()
    for query in title_queries:
        # Adzuna's what_or matches any supplied term. Keep useful title tokens,
        # remove punctuation, and leave relevance filtering to the caller.
        cleaned = re.sub(r"[^\w+#.]", " ", query, flags=re.UNICODE)
        for term in cleaned.split():
            key = term.casefold()
            if key and key not in seen:
                seen.add(key)
                terms.append(term)
    return " ".join(terms[:20])


def _request_adzuna(country_code: str, what_or: str, location: str, page: int, max_days_old: int) -> dict[str, Any]:
    app_id = os.getenv("ADZUNA_APP_ID", "")
    app_key = os.getenv("ADZUNA_APP_KEY", "")
    if not app_id or not app_key or app_id == "replace-me" or app_key == "replace-me":
        return {"jobs": [], "count": 0, "error": "Add Adzuna credentials to the local .env file.", "api_calls_used": 0, "cache_hit": False, "stop_search": True}

    url = f"https://api.adzuna.com/v1/api/jobs/{country_code.lower()}/search/{page}"
    params = {
        "app_id": app_id,
        "app_key": app_key,
        "what_or": what_or,
        "where": location,
        "results_per_page": RESULTS_PER_PAGE,
        "max_days_old": max_days_old,
        "sort_by": "relevance",
        "content-type": "application/json",
    }
    if not _reserve_total_call():
        return {
            "jobs": [], "count": 0, "api_calls_used": 0, "cache_hit": False,
            "error": "The local Adzuna call budget is exhausted or its usage ledger is unreadable. Check cache/adzuna_usage.json; raise ADZUNA_TOTAL_CALL_BUDGET only if your account has remaining calls.",
            "stop_search": True,
        }
    try:
        # One call here equals one Adzuna quota request. No hidden retries.
        response = requests.get(url, params=params, timeout=20)
        response.raise_for_status()
        payload = response.json()
        jobs = [_normalize_job(item, country_code) for item in payload.get("results", [])]
        return {
            "jobs": jobs,
            "count": payload.get("count", len(jobs)),
            "api_calls_used": 1,
            "cache_hit": False,
            "error": None,
            "stop_search": False,
        }
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else None
        return {
            "jobs": [], "count": 0, "api_calls_used": 1, "cache_hit": False,
            "error": f"Adzuna returned HTTP {status or 'error'}.",
            "stop_search": status in {401, 403, 410, 429},
        }
    except requests.Timeout:
        return {"jobs": [], "count": 0, "api_calls_used": 1, "cache_hit": False, "error": "Adzuna request timed out.", "stop_search": False}
    except requests.ConnectionError:
        return {"jobs": [], "count": 0, "api_calls_used": 1, "cache_hit": False, "error": "Could not connect to Adzuna.", "stop_search": False}
    except ValueError:
        return {"jobs": [], "count": 0, "api_calls_used": 1, "cache_hit": False, "error": "Adzuna returned invalid JSON.", "stop_search": False}
    except Exception:
        return {"jobs": [], "count": 0, "api_calls_used": 1, "cache_hit": False, "error": "Adzuna response could not be processed.", "stop_search": False}


@tool
def search_jobs(
    title_queries: list[str],
    location: str,
    country_code: str,
    page: int = 1,
    max_days_old: int = 30,
    use_cache: bool = True,
    allow_api_call: bool = True,
) -> dict[str, Any]:
    """Search Adzuna once using a set of closely related job-title variants.

    The variants are combined with Adzuna's what_or query, which can match any
    supplied word. Results are sorted by relevance and capped at 50 per page.
    Use title variants for the same role family; the graph checks returned
    titles for relevance before counting them. A cache hit uses no API call.
    """
    if len(country_code) != 2 or not country_code.isalpha():
        return {"jobs": [], "count": 0, "error": "country_code must be a two-letter country code.", "api_calls_used": 0, "cache_hit": False, "stop_search": True}
    cleaned_queries = [q.strip() for q in title_queries if isinstance(q, str) and q.strip()][:5]
    if not cleaned_queries:
        return {"jobs": [], "count": 0, "error": "No valid title variants were supplied.", "api_calls_used": 0, "cache_hit": False, "stop_search": False}
    what_or = _what_or_terms(cleaned_queries)
    key = _cache_key(country_code, what_or, location, page, max_days_old)

    if use_cache:
        cached = _read_cached(key, _cache_ttl())
        if cached is not None:
            return {**cached, "cache_hit": True, "api_calls_used": 0}

    if not allow_api_call:
        return {"jobs": [], "count": 0, "error": "This run has reached its three-call Adzuna budget.", "api_calls_used": 0, "cache_hit": False, "stop_search": True}

    result = _request_adzuna(country_code, what_or, location, page, max_days_old)
    if use_cache and not result.get("error"):
        _write_cached(key, result)
    return {**result, "query": what_or, "location": location, "country_code": country_code.lower()}

