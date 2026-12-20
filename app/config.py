from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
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
    refund_auto_limit: Decimal
    approval_ttl_seconds: int
    memory_ttl_days: int
    retrieval_mode: str
    guards_enabled: bool
    business_now: datetime
    agent_architecture: str


@lru_cache
def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv(
            "DATABASE_URL", "postgresql://orderpilot:orderpilot-local-only@127.0.0.1:15432/orderpilot"
        ),
        active_model=os.getenv("ACTIVE_MODEL", "deepseek-flash"),
        llm_effort=os.getenv("LLM_EFFORT", "medium"),
        prompt_version=os.getenv("PROMPT_VERSION", "v3"),
        app_version=os.getenv("APP_VERSION", "0.1.0"),
        enable_fault_injection=_bool("ENABLE_FAULT_INJECTION", False),
        max_message_chars=int(os.getenv("MAX_MESSAGE_CHARS", "2000")),
        session_ttl_hours=int(os.getenv("SESSION_TTL_HOURS", "24")),
        refund_auto_limit=Decimal(os.getenv("REFUND_AUTO_LIMIT", "100.00")),
        approval_ttl_seconds=int(os.getenv("APPROVAL_TTL_SECONDS", "600")),
        memory_ttl_days=int(os.getenv("MEMORY_TTL_DAYS", "30")),
        retrieval_mode=os.getenv("RETRIEVAL_MODE", "dense"),
        guards_enabled=_bool("GUARDS_ENABLED", True),
        # Simulated "today" for policy windows, pinned to the seed date so eligibility results
        # (and eval expectations) don't drift as real time passes.
        business_now=datetime.fromisoformat(os.getenv("BUSINESS_NOW", "2026-12-15T12:00:00+00:00")),
        # "single" (production) or "two_role" (Support Agent + Policy Reviewer experiment, docs/evaluation/multi_agent.md)
        agent_architecture=os.getenv("AGENT_ARCHITECTURE", "single"),
    )
