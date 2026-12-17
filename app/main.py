"""FastAPI entrypoint."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.api.chat import router as chat_router
from app.config import get_settings
from app.database.db import init_db, ping
from app.observability.telemetry import setup_telemetry
from app.agent.mcp_gateway import get_gateway
from app.retrieval.policies import get_index
from app.tools.executor import HANDLERS

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    setup_telemetry(settings.app_version)
    init_db()
    # Warm up so the first customer doesn't pay for MCP session start and embedding-model load.
    get_gateway()
    get_index()
    yield


settings = get_settings()
app = FastAPI(title="OrderPilot", version=settings.app_version, lifespan=lifespan)
app.include_router(chat_router)


@app.get("/health")
def health() -> JSONResponse:
    db_ok = ping()
    body = {
        "status": "ok" if db_ok else "degraded",
        "database": db_ok,
        "app_version": settings.app_version,
        "prompt_version": settings.prompt_version,
        "model": settings.active_model,
        "tools_available": sorted(HANDLERS),
    }
    return JSONResponse(body, status_code=200 if db_ok else 503)
