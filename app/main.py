"""FastAPI entrypoint."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.chat import router as chat_router
from app.config import get_settings
from app.database.db import close_admin_pool, init_db, ping
from app.observability.telemetry import setup_telemetry
from app.agent.mcp_gateway import get_gateway
from app.memory.case_memory import purge_expired
from app.retrieval.policies import get_index
from app.tools.executor import HANDLERS

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    setup_telemetry(settings.app_version)
    if settings.admin_database_url:
        init_db()
        close_admin_pool()
    else:
        logging.getLogger(__name__).info(
            "ADMIN_DATABASE_URL not set; skipping DB schema/role/seed init"
        )
    purge_expired()  # memory retention: expired case memory is deleted, not just hidden
    # Warm up so the first customer doesn't pay for MCP session start and embedding-model load.
    get_gateway()
    get_index()
    yield


settings = get_settings()
app = FastAPI(title="OrderPilot", version=settings.app_version, lifespan=lifespan)
app.include_router(chat_router)

_STATIC = Path(__file__).with_name("static")
app.mount("/static", StaticFiles(directory=_STATIC), name="static")


@app.get("/", include_in_schema=False)
def ui() -> FileResponse:
    return FileResponse(_STATIC / "index.html")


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
        "fault_injection": settings.enable_fault_injection,
        "guards": settings.guards_enabled,
        "refund_auto_limit": str(settings.refund_auto_limit),
    }
    return JSONResponse(body, status_code=200 if db_ok else 503)
