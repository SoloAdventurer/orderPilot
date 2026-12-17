"""OpenTelemetry setup and helpers. Names come from conventions.py.

`setup_telemetry()` is called once by the API process; until then (tests, evals) the
OTel API is a no-op, so the helpers below are always safe to call. Never put
message text or personal data in attributes.
"""

from __future__ import annotations

import functools
import os
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from opentelemetry import context, metrics, propagate, trace

from app.observability import conventions as c

tracer = trace.get_tracer("orderpilot")
_meter = metrics.get_meter("orderpilot")


def _counter(prom_name: str, description: str):
    # The Prometheus exporter appends "_total" to counters.
    return _meter.create_counter(prom_name.removesuffix("_total"), description=description)


requests_total = _counter(c.METRIC_REQUESTS, "Chat requests by intent and outcome")
request_duration = _meter.create_histogram(c.METRIC_REQUEST_DURATION, unit="s", description="Chat request latency")
tool_calls_total = _counter(c.METRIC_TOOL_CALLS, "Tool calls by tool, outcome and error code")
tool_duration = _meter.create_histogram(c.METRIC_TOOL_DURATION, unit="s", description="Tool latency incl. retries")
llm_tokens_total = _counter(c.METRIC_LLM_TOKENS, "LLM tokens by model and direction")
llm_duration = _meter.create_histogram(c.METRIC_LLM_DURATION, unit="s", description="LLM call latency")
escalations_total = _counter(c.METRIC_ESCALATIONS, "Escalations to a human by reason")
guard_blocks_total = _counter(c.METRIC_GUARD_BLOCKS, "Tool calls refused by a guard")
approvals_total = _counter(c.METRIC_APPROVALS, "Approval lifecycle events by decision")

_configured = False


def setup_telemetry(service_version: str) -> None:
    """Export traces and metrics over OTLP/HTTP to the collector. Idempotent."""
    global _configured
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if _configured or not endpoint or os.getenv("OTEL_SDK_DISABLED", "").lower() == "true":
        return
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    resource = Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME", "orderpilot"),
                                "service.version": service_version})
    base = endpoint.rstrip("/")
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{base}/v1/traces")))
    trace.set_tracer_provider(provider)
    reader = PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=f"{base}/v1/metrics"),
                                           export_interval_millis=10_000)
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader]))
    _configured = True


def traced_node(node: str) -> Callable:
    """Decorator: one span per LangGraph node execution."""

    def wrap(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def inner(state: Mapping[str, Any], *args: Any, **kwargs: Any) -> Any:
            with tracer.start_as_current_span(c.SPAN_NODE.format(node=node)) as span:
                span.set_attribute(c.ATTR_NODE, node)
                span.set_attribute(c.ATTR_CORRELATION_ID, state.get("correlation_id", ""))
                span.set_attribute(c.ATTR_STEP_COUNT, state.get("step_count", 0))
                span.set_attribute(c.ATTR_PROMPT_VERSION, state.get("prompt_version", ""))
                return fn(state, *args, **kwargs)

        return inner

    return wrap


@contextmanager
def llm_span(model: str, provider: str, prompt_version: str = "") -> Iterator[Callable[[int, int], None]]:
    """Span + metrics around one LLM call; call the yielded function with token usage."""
    started = time.perf_counter()
    with tracer.start_as_current_span(c.SPAN_LLM) as span:
        span.set_attribute(c.ATTR_LLM_SYSTEM, provider)
        span.set_attribute(c.ATTR_LLM_MODEL, model)
        span.set_attribute(c.ATTR_PROMPT_VERSION, prompt_version)

        def usage(input_tokens: int, output_tokens: int) -> None:
            span.set_attribute(c.ATTR_LLM_INPUT_TOKENS, input_tokens)
            span.set_attribute(c.ATTR_LLM_OUTPUT_TOKENS, output_tokens)
            llm_tokens_total.add(input_tokens, {"model": model, "direction": "input"})
            llm_tokens_total.add(output_tokens, {"model": model, "direction": "output"})

        try:
            yield usage
        finally:
            seconds = time.perf_counter() - started
            span.set_attribute("orderpilot.llm.latency_ms", round(seconds * 1000, 1))
            llm_duration.record(seconds, {"model": model})


def record_tool(name: str, ok: bool, error_code: str | None, attempt: int, seconds: float) -> None:
    span = trace.get_current_span()
    span.set_attribute(c.ATTR_TOOL_NAME, name)
    span.set_attribute(c.ATTR_TOOL_OUTCOME, "ok" if ok else "error")
    span.set_attribute(c.ATTR_TOOL_ATTEMPT, attempt)
    if error_code:
        span.set_attribute(c.ATTR_TOOL_ERROR_CODE, error_code)
    tool_calls_total.add(1, {"tool": name, "outcome": "ok" if ok else "error", "error_code": error_code or "none"})
    tool_duration.record(seconds, {"tool": name})


# ---- W3C trace context across the MCP hop (client -> server run on another event loop/thread)

def inject_trace_context() -> dict[str, str]:
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return carrier


@contextmanager
def attached_trace_context(carrier: Mapping[str, str] | None) -> Iterator[None]:
    token = context.attach(propagate.extract(dict(carrier or {})))
    try:
        yield
    finally:
        context.detach(token)
