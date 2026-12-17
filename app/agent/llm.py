"""LLM provider adapter: one interface, several candidate models (C2 comparison).

The agent keeps its conversation in Anthropic content-block format. `AnthropicLLM`
calls Claude through the official SDK; `OpenAICompatLLM` translates those blocks to
and from the OpenAI chat format for Gemini and DeepSeek. `ScriptedLLM` replays fixed
responses so graph logic can be tested offline and deterministically.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic
import openai

# Per-1M-token list prices (USD) for cost-per-task reporting. DeepSeek uses peak rates
# (off-peak is half); Gemini 3.8 Flash uses the standard rate that applies from 2027-01-01.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-4-5": (1.00, 5.00),
    "gemini-3.8-flash": (1.50, 7.50),
    "deepseek-v4-pro": (1.32, 3.96),
    "deepseek-flash": (0.30, 1.20),
}
# OpenAI-compatible providers, selected by model-name prefix: (base_url, API-key env var).
_COMPAT_PROVIDERS = {
    "gemini-": ("https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY"),
    "deepseek-": ("https://api.deepseek.com", "DEEPSEEK_API_KEY"),
}
# Models that accept server-side refusal fallbacks ("default" mode) and the effort parameter.
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-opus-5", "claude-fable-5-1"}
_NO_EFFORT_MODELS = {"claude-haiku-4-5"}
_ECHO_TYPES = {"text", "thinking", "redacted_thinking", "tool_use"}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float | None:
    if model not in PRICES:
        return None
    pin, pout = PRICES[model]
    return round((input_tokens * pin + output_tokens * pout) / 1_000_000, 6)


@dataclass
class LLMResponse:
    content: list[dict[str, Any]]  # blocks to append verbatim as the assistant message
    text: str
    tool_calls: list[dict[str, Any]]  # [{"id", "name", "input"}]
    stop_reason: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0


class LLMError(Exception):
    """Provider failure the agent should turn into a graceful escalation."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


class LLM(Protocol):
    model: str

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse: ...


def _echo_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """After a mid-output fallback, only text blocks before the last `fallback` marker may be echoed."""
    boundary = max((i for i, b in enumerate(blocks) if b.get("type") == "fallback"), default=-1)
    kept = []
    for i, b in enumerate(blocks):
        if b.get("type") not in _ECHO_TYPES:
            continue
        if i < boundary and b["type"] != "text":
            continue
        kept.append(b)
    return kept


class AnthropicLLM:
    def __init__(self, model: str, effort: str = "medium", max_tokens: int = 8000, timeout_s: float = 60.0):
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        self._client: anthropic.Anthropic | None = None

    def _get_client(self) -> anthropic.Anthropic:
        # Created lazily so missing credentials surface as an LLMError per request, not at import.
        if self._client is None:
            self._client = anthropic.Anthropic(timeout=self.timeout_s, max_retries=2)
        return self._client

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": messages,
            "tools": tools,
        }
        if self.model not in _NO_EFFORT_MODELS:
            kwargs["output_config"] = {"effort": self.effort}
        started = time.perf_counter()
        try:
            client = self._get_client()
            if self.model in _FALLBACK_MODELS:
                resp = client.beta.messages.create(
                    **kwargs, betas=["server-side-fallback-2026-07-01"], fallbacks="default"
                )
            else:
                resp = client.messages.create(**kwargs)
        except (anthropic.AuthenticationError, anthropic.CredentialsError) as exc:
            raise LLMError("auth", "LLM credentials are missing or invalid.") from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("rate_limit", "LLM rate limit reached.") from exc
        except anthropic.BadRequestError as exc:
            raise LLMError("bad_request", f"LLM rejected the request: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError("server", f"LLM provider error {exc.status_code}.") from exc
        except anthropic.APIConnectionError as exc:  # includes timeouts
            raise LLMError("connection", "Could not reach the LLM provider.") from exc
        except TypeError as exc:  # SDK raises this when no credentials are configured at all
            if "authentication" not in str(exc).lower():
                raise
            raise LLMError("auth", "No LLM credentials configured.") from exc

        blocks = [b.to_dict() for b in resp.content]
        return LLMResponse(
            content=_echo_blocks(blocks),
            text="".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip(),
            tool_calls=[{"id": b["id"], "name": b["name"], "input": b.get("input", {})}
                        for b in blocks if b.get("type") == "tool_use"],
            stop_reason=resp.stop_reason or "unknown",
            model=resp.model,
            input_tokens=resp.usage.input_tokens,
            output_tokens=resp.usage.output_tokens,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
        )


def _to_openai_messages(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "content": content})
            continue
        if m["role"] == "assistant":
            msg: dict[str, Any] = {
                "role": "assistant",
                "content": "".join(b.get("text", "") for b in content if b["type"] == "text") or None,
            }
            calls = []
            for b in content:
                if b["type"] == "tool_use":
                    call = {"id": b["id"], "type": "function",
                            "function": {"name": b["name"], "arguments": json.dumps(b.get("input", {}))}}
                    if b.get("extra_content"):  # Gemini thought signature; must be echoed back
                        call["extra_content"] = b["extra_content"]
                    calls.append(call)
                elif b["type"] == "reasoning":  # DeepSeek wants its reasoning back within a tool loop
                    msg["reasoning_content"] = b["text"]
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        text = []
        for b in content:
            if b["type"] == "tool_result":
                out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": str(b["content"])})
            elif b["type"] == "text":
                text.append(b["text"])
        if text:
            out.append({"role": "user", "content": "\n".join(text)})
    return out


_FINISH_REASONS = {"tool_calls": "tool_use", "stop": "end_turn", "length": "max_tokens"}


class OpenAICompatLLM:
    """Gemini / DeepSeek through their OpenAI-compatible chat endpoints."""

    def __init__(self, model: str, effort: str = "medium", max_tokens: int = 8000, timeout_s: float = 60.0):
        prefix = next((p for p in _COMPAT_PROVIDERS if model.startswith(p)), None)
        if prefix is None:
            raise ValueError(f"No OpenAI-compatible provider for model {model!r}")
        self.base_url, self.key_env = _COMPAT_PROVIDERS[prefix]
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        self._client: openai.OpenAI | None = None

    def _get_client(self) -> openai.OpenAI:
        # Created lazily so missing credentials surface as an LLMError per request, not at import.
        if self._client is None:
            key = os.getenv(self.key_env)
            if not key:
                raise LLMError("auth", f"{self.key_env} is not configured.")
            self._client = openai.OpenAI(api_key=key, base_url=self.base_url, timeout=self.timeout_s, max_retries=2)
        return self._client

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": _to_openai_messages(system, messages),
            "tools": [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                        "parameters": t["input_schema"]}} for t in tools],
        }
        if self.model.startswith("gemini-"):
            kwargs["reasoning_effort"] = self.effort
        started = time.perf_counter()
        try:
            resp = self._get_client().chat.completions.create(**kwargs)
        except openai.AuthenticationError as exc:
            raise LLMError("auth", "LLM credentials are missing or invalid.") from exc
        except openai.RateLimitError as exc:
            raise LLMError("rate_limit", "LLM rate limit reached.") from exc
        except openai.BadRequestError as exc:
            raise LLMError("bad_request", f"LLM rejected the request: {exc.message}") from exc
        except openai.APIStatusError as exc:
            raise LLMError("server", f"LLM provider error {exc.status_code}.") from exc
        except openai.APIConnectionError as exc:  # includes timeouts
            raise LLMError("connection", "Could not reach the LLM provider.") from exc
        if not resp.choices:
            raise LLMError("server", "LLM provider returned no choices.")

        choice = resp.choices[0]
        msg = choice.message.model_dump()
        blocks: list[dict[str, Any]] = []
        if msg.get("reasoning_content"):
            blocks.append({"type": "reasoning", "text": msg["reasoning_content"]})
        text = (msg.get("content") or "").strip()
        if text:
            blocks.append({"type": "text", "text": text})
        tool_calls = []
        for tc in msg.get("tool_calls") or []:
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}  # the tool's input validation reports this back to the model
            block = {"type": "tool_use", "id": tc.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                     "name": tc["function"]["name"], "input": args}
            if tc.get("extra_content"):
                block["extra_content"] = tc["extra_content"]
            blocks.append(block)
            tool_calls.append({"id": block["id"], "name": block["name"], "input": args})
        usage = resp.usage
        return LLMResponse(
            content=blocks,
            text=text,
            tool_calls=tool_calls,
            stop_reason="tool_use" if tool_calls else _FINISH_REASONS.get(choice.finish_reason or "", "unknown"),
            model=resp.model or self.model,
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
        )


def make_llm(model: str, effort: str = "medium") -> LLM:
    """Pick the provider adapter from the model name."""
    if model.startswith("claude-"):
        return AnthropicLLM(model, effort=effort)
    return OpenAICompatLLM(model, effort=effort)


@dataclass
class ScriptedLLM:
    """Test double: returns queued responses in order. Each item is a list of blocks."""

    script: Sequence[list[dict[str, Any]]]
    model: str = "scripted"
    calls: list[list[dict[str, Any]]] = field(default_factory=list)

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        if len(self.calls) >= len(self.script):
            raise LLMError("script_exhausted", "ScriptedLLM ran out of responses.")
        blocks = self.script[len(self.calls)]
        self.calls.append(messages)
        tool_calls = [{"id": b["id"], "name": b["name"], "input": b["input"]} for b in blocks if b["type"] == "tool_use"]
        return LLMResponse(
            content=blocks,
            text="".join(b.get("text", "") for b in blocks if b["type"] == "text"),
            tool_calls=tool_calls,
            stop_reason="tool_use" if tool_calls else "end_turn",
            model=self.model,
            input_tokens=100,
            output_tokens=20,
        )
