"""FastAPI entrypoint. M1 builds /chat and approval endpoints on Day 1-3."""

from __future__ import annotations

import os

from fastapi import FastAPI

from app.tools.schemas import TOOLS

app = FastAPI(title="OrderPilot", version=os.getenv("APP_VERSION", "0.0.0"))


@app.get("/health")
def health() -> dict[str, object]:
    return {
        "status": "ok",
        "app_version": app.version,
        "prompt_version": os.getenv("PROMPT_VERSION", "v1"),
        "tools": sorted(TOOLS),
    }
