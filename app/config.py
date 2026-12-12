"""Runtime configuration and provider setup."""

from __future__ import annotations

import os

from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI

load_dotenv()

MAX_ADZUNA_CALLS_PER_RUN = 3


def make_model() -> ChatGoogleGenerativeAI:
    """Create the configured chat model; credentials stay in the environment."""
    api_key = os.getenv("GOOGLE_API_KEY", "")
    if not api_key or api_key == "replace-me":
        raise RuntimeError("Add GOOGLE_API_KEY to your local .env file to run the agent.")
    return ChatGoogleGenerativeAI(
        model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        google_api_key=api_key,
    )


def target_postings() -> int:
    return int(os.getenv("TARGET_POSTINGS", "60"))


def minimum_postings() -> int:
    return int(os.getenv("MIN_POSTINGS", "20"))


def analysis_batch_size() -> int:
    return max(1, min(200, int(os.getenv("ANALYSIS_BATCH_SIZE", "100"))))

