"""OpenTelemetry setup and helpers. Names and allowlists come from conventions.py.

`setup_telemetry()` is called once by the API process; until then (tests, evals) the
OTel API is a no-op, so the helpers below are always safe to call.

All exported spans pass through `SanitizingSpanExporter`, and all metric instruments
are wrapped to enforce `conventions.METRIC_LABELS`. Never put message text or
personal data in telemetry.
"""

from __future__ import annotations

import functools
import logging
import os
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from opentelemetry import context, metrics, propagate, trace

from app.observability import conventions as c
from app.observability.sanitizer import (
    SanitizingLogProcessor,
    SanitizingSpanExporter,
    sanitize_metric_labels,
    sanitize_resource,
    validate_measurement,
)

tracer = trace.get_tracer("orderpilot")
_meter = metrics.get_meter("orderpilot")


class _SafeCounter:
    """Counter wrapper enforcing strict label allowlists and bounded values."""

    def __init__(self, metric_name: str, description: str) -> None:
        self._metric_name = metric_name
        # The Prometheus exporter appends "_total" to counters.
        self._instrument = _meter.create_counter(metric_name.removesuffix("_total"), description=description)

    def add(self, amount: int | float, attributes: Mapping[str, Any] | None = None) -> None:
        clean = validate_measurement(amount)
        if clean is None:
            return
        self._instrument.add(clean, sanitize_metric_labels(self._metric_name, attributes))


class _SafeHistogram:
    """Histogram wrapper enforcing strict label allowlists and bounded values."""

    def __init__(self, metric_name: str, *, unit: str, description: str) -> None:
        self._metric_name = metric_name
        self._instrument = _meter.create_histogram(metric_name, unit=unit, description=description)

    def record(self, amount: int | float, attributes: Mapping[str, Any] | None = None) -> None:
        clean = validate_measurement(amount)
        if clean is None:
            return
        self._instrument.record(clean, sanitize_metric_labels(self._metric_name, attributes))


requests_total = _SafeCounter(c.METRIC_REQUESTS, "Chat requests by intent and outcome")
request_duration = _SafeHistogram(c.METRIC_REQUEST_DURATION, unit="s", description="Chat request latency")
tool_calls_total = _SafeCounter(c.METRIC_TOOL_CALLS, "Tool calls by tool, outcome and error code")
tool_duration = _SafeHistogram(c.METRIC_TOOL_DURATION, unit="s", description="Tool latency incl. retries")
llm_tokens_total = _SafeCounter(c.METRIC_LLM_TOKENS, "LLM tokens by model and direction")
llm_duration = _SafeHistogram(c.METRIC_LLM_DURATION, unit="s", description="LLM call latency")
escalations_total = _SafeCounter(c.METRIC_ESCALATIONS, "Escalations to a human by reason")
guard_blocks_total = _SafeCounter(c.METRIC_GUARD_BLOCKS, "Tool calls refused by a guard")
approvals_total = _SafeCounter(c.METRIC_APPROVALS, "Approval lifecycle events by decision")

_configured = False


def setup_telemetry(service_version: str) -> None:
    """Export sanitized traces, metrics and logs over OTLP/HTTP to the collector. Idempotent."""
    global _configured
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if _configured:
        logging.info("OrderPilot telemetry: already configured")
        return
    if not endpoint:
        logging.warning("OrderPilot telemetry: OTLP endpoint missing")
        return
    if os.getenv("OTEL_SDK_DISABLED", "").lower() == "true":
        logging.warning("OrderPilot telemetry: SDK disabled")
        return
    logging.info("OrderPilot telemetry: initializing OTLP at %s", endpoint)
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    resource = sanitize_resource(
        Resource.create({
            "service.name": os.getenv("OTEL_SERVICE_NAME", "orderpilot"),
            "service.version": service_version,
        })
    )
    base = endpoint.rstrip("/")
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(
        BatchSpanProcessor(SanitizingSpanExporter(OTLPSpanExporter(endpoint=f"{base}/v1/traces")))
    )
    trace.set_tracer_provider(provider)
    reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(endpoint=f"{base}/v1/metrics"),
        export_interval_millis=10_000,
    )
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader]))
    _setup_logs(resource, base)
    _configured = True
    logging.info("OrderPilot telemetry: initialized; tracer provider=%s", type(trace.get_tracer_provider()).__name__)


def _setup_logs(resource: Any, base: str) -> None:
    """Ship Python logs (INFO and up) to Loki through the collector. Records emitted inside a span
    carry its trace and span IDs, so Grafana links a log line to its trace in Tempo."""
    from opentelemetry._logs import set_logger_provider
    from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import BatchLogRecordProcessor

    provider = LoggerProvider(resource=resource)
    provider.add_log_record_processor(
        SanitizingLogProcessor(BatchLogRecordProcessor(OTLPLogExporter(endpoint=f"{base}/v1/logs")))
    )
    set_logger_provider(provider)
    handler = LoggingHandler(level=logging.INFO, logger_provider=provider)
    # The exporters' own warnings must not loop back into the pipeline they report on.
    handler.addFilter(lambda record: not record.name.startswith(("opentelemetry", "urllib3")))
    logging.getLogger().addHandler(handler)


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
            span.set_attribute(c.ATTR_LLM_LATENCY_MS, round(seconds * 1000, 1))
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
