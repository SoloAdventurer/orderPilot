from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes"}


@dataclass(frozen=True)
class Settings:
    database_url: str
    active_model: str
    llm_effort: str
    prompt_version: str
    app_version: str
    enable_fault_injection: bool
    max_message_chars: int
    session_ttl_hours: int


@lru_cache
def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv(
            "DATABASE_URL", "postgresql://orderpilot:orderpilot-local-only@127.0.0.1:15432/orderpilot"
        ),
        active_model=os.getenv("ACTIVE_MODEL", "claude-sonnet-5-5"),
        llm_effort=os.getenv("LLM_EFFORT", "medium"),
        prompt_version=os.getenv("PROMPT_VERSION", "v1"),
        app_version=os.getenv("APP_VERSION", "0.1.0"),
        enable_fault_injection=_bool("ENABLE_FAULT_INJECTION", False),
        max_message_chars=int(os.getenv("MAX_MESSAGE_CHARS", "2000")),
        session_ttl_hours=int(os.getenv("SESSION_TTL_HOURS", "24")),
    )
