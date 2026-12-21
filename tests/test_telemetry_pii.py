"""End-to-end telemetry PII protection tests using capture exporter and metric reader."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence

import pytest
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import Link, StatusCode

from app.observability import conventions as c
from app.observability import telemetry
from app.observability.sanitizer import REDACTED, SanitizingSpanExporter, sanitize_resource

SAMPLE_EMAIL = "alice.smith@example.test"
SAMPLE_PHONE = "+1-415-555-0199"
SAMPLE_CARD = "4111-1111-1111-1111"
SAMPLE_ADDRESS = "742 Evergreen Terrace Apt 4B"
SAMPLE_FREE_TEXT = "Please refund my broken ceramic mug, my dog ate the box"
SAMPLE_SECRET = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"


class _CaptureExporter(SpanExporter):
    def __init__(self) -> None:
        self.spans: list[ReadableSpan] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.spans.extend(spans)
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        pass


def _make_tracing_harness(resource_attrs: dict | None = None):
    capture = _CaptureExporter()
    resource = Resource.create(
        resource_attrs
        or {
            "service.name": "orderpilot",
            "service.version": "0.1.0",
            "user.email": SAMPLE_EMAIL,
            "customer.address": SAMPLE_ADDRESS,
        }
    )
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(SimpleSpanProcessor(SanitizingSpanExporter(capture)))
    return provider, provider.get_tracer("orderpilot"), capture


def _serialized(span: ReadableSpan) -> str:
    return span.to_json(indent=None)


def _metric_points(reader: InMemoryMetricReader) -> dict[str, list[dict]]:
    data = reader.get_metrics_data()
    out: dict[str, list[dict]] = {}
    if not data:
        return out
    for rm in data.resource_metrics:
        for sm in rm.scope_metrics:
            for metric in sm.metrics:
                pts = []
                for dp in metric.data.data_points:
                    pts.append({"attrs": dict(dp.attributes or {}), "dp": dp})
                out[metric.name] = pts
    return out


def test_span_drops_pii_and_unknown_attributes_and_preserves_safe_metadata():
    provider, tracer, capture = _make_tracing_harness()
    corr_id = uuid.uuid4().hex
    session_id = "SES-0123456789ab"

    with tracer.start_as_current_span(c.SPAN_REQUEST) as span:
        # Approved safe attributes
        span.set_attribute(c.ATTR_SESSION_ID, session_id)
        span.set_attribute(c.ATTR_CORRELATION_ID, corr_id)
        span.set_attribute(c.ATTR_INTENT, "track_order")
        span.set_attribute(c.ATTR_OUTCOME, "answer")
        span.set_attribute(c.ATTR_PROMPT_VERSION, "v3")
        span.set_attribute(c.ATTR_APP_VERSION, "0.1.0")
        span.set_attribute(c.ATTR_STEP_COUNT, 2)
        span.set_attribute(c.ATTR_RETRIEVAL_K, 3)
        span.set_attribute(c.ATTR_RETRIEVAL_SOURCES, ["refund-policy@v2#1", f"bad:{SAMPLE_EMAIL}"])
        span.set_attribute(c.ATTR_LLM_SYSTEM, "deepseek")
        span.set_attribute(c.ATTR_LLM_MODEL, "deepseek-flash")
        span.set_attribute(c.ATTR_LLM_INPUT_TOKENS, 120)
        span.set_attribute(c.ATTR_LLM_OUTPUT_TOKENS, 45)
        span.set_attribute(c.ATTR_LLM_LATENCY_MS, 250.5)

        # Unapproved / PII-bearing attributes
        span.set_attribute("customer.email", SAMPLE_EMAIL)
        span.set_attribute("customer.phone", SAMPLE_PHONE)
        span.set_attribute("payment.card", SAMPLE_CARD)
        span.set_attribute("shipping.address", SAMPLE_ADDRESS)
        span.set_attribute("customer.message", SAMPLE_FREE_TEXT)
        span.set_attribute("auth.header", SAMPLE_SECRET)
        span.set_attribute("orderpilot.extra_unknown", "should-drop")

        # Event with PII and unapproved attributes
        span.add_event(
            f"customer_msg_{SAMPLE_EMAIL}",
            {
                "message": SAMPLE_FREE_TEXT,
                "email": SAMPLE_EMAIL,
                c.ATTR_OUTCOME: "escalate",
            },
        )

    provider.force_flush()
    assert len(capture.spans) == 1
    exported = capture.spans[0]
    blob = _serialized(exported)

    for forbidden in (SAMPLE_EMAIL, SAMPLE_PHONE, SAMPLE_CARD, SAMPLE_ADDRESS, SAMPLE_FREE_TEXT, SAMPLE_SECRET):
        assert forbidden not in blob

    attrs = dict(exported.attributes or {})
    assert attrs[c.ATTR_SESSION_ID] == session_id
    assert attrs[c.ATTR_CORRELATION_ID] == corr_id
    assert attrs[c.ATTR_INTENT] == "track_order"
    assert attrs[c.ATTR_OUTCOME] == "answer"
    assert attrs[c.ATTR_PROMPT_VERSION] == "v3"
    assert attrs[c.ATTR_APP_VERSION] == "0.1.0"
    assert attrs[c.ATTR_STEP_COUNT] == 2
    assert attrs[c.ATTR_RETRIEVAL_K] == 3
    assert attrs[c.ATTR_RETRIEVAL_SOURCES] == ("refund-policy@v2#1",)
    assert attrs[c.ATTR_LLM_SYSTEM] == "deepseek"
    assert attrs[c.ATTR_LLM_MODEL] == "deepseek-flash"
    assert attrs[c.ATTR_LLM_INPUT_TOKENS] == 120
    assert attrs[c.ATTR_LLM_OUTPUT_TOKENS] == 45
    assert attrs[c.ATTR_LLM_LATENCY_MS] == 250.5
    assert set(attrs) <= c.ALLOWED_SPAN_ATTRIBUTE_KEYS

    # Resource attributes sanitized too.
    res_attrs = dict(exported.resource.attributes)
    assert res_attrs["service.name"] == "orderpilot"
    assert res_attrs["service.version"] == "0.1.0"
    assert set(res_attrs) <= c.ALLOWED_RESOURCE_ATTRIBUTE_KEYS

    # Event name and attributes sanitized.
    assert len(exported.events) == 1
    ev = exported.events[0]
    assert ev.name == "redacted_event"
    assert dict(ev.attributes or {}) == {c.ATTR_OUTCOME: "escalate"}


def test_span_rejects_oversized_malformed_and_wrong_type_values():
    provider, tracer, capture = _make_tracing_harness()
    with tracer.start_as_current_span(c.SPAN_REQUEST) as span:
        span.set_attribute(c.ATTR_SESSION_ID, SAMPLE_EMAIL)
        span.set_attribute(c.ATTR_CORRELATION_ID, "not-a-32-char-hex-id")
        span.set_attribute(c.ATTR_PROMPT_VERSION, "v" * 200)
        span.set_attribute(c.ATTR_INTENT, "X" * 500)
        span.set_attribute(c.ATTR_STEP_COUNT, True)  # bool must not pass as int
        span.set_attribute(c.ATTR_TOOL_ATTEMPT, 9999)
        span.set_attribute(c.ATTR_LLM_LATENCY_MS, float("inf"))
        span.set_attribute(c.ATTR_LLM_INPUT_TOKENS, -5)
        span.set_attribute(c.ATTR_RETRIEVAL_SOURCES, [f"policy-{i}@v1#1" for i in range(30)])

    provider.force_flush()
    attrs = dict(capture.spans[0].attributes or {})
    for dropped in (
        c.ATTR_SESSION_ID,
        c.ATTR_CORRELATION_ID,
        c.ATTR_PROMPT_VERSION,
        c.ATTR_INTENT,
        c.ATTR_STEP_COUNT,
        c.ATTR_TOOL_ATTEMPT,
        c.ATTR_LLM_LATENCY_MS,
        c.ATTR_LLM_INPUT_TOKENS,
    ):
        assert dropped not in attrs
    assert len(attrs[c.ATTR_RETRIEVAL_SOURCES]) == 20


def test_span_sanitizes_exception_message_stacktrace_and_status_description():
    provider, tracer, capture = _make_tracing_harness()
    secret_msg = (
        f"boom for {SAMPLE_EMAIL} phone={SAMPLE_PHONE} "
        f"card={SAMPLE_CARD} addr={SAMPLE_ADDRESS} text={SAMPLE_FREE_TEXT}"
    )

    with pytest.raises(RuntimeError):
        with tracer.start_as_current_span(c.SPAN_LLM):
            raise RuntimeError(secret_msg)

    provider.force_flush()
    exported = capture.spans[0]
    blob = _serialized(exported)
    for forbidden in (SAMPLE_EMAIL, SAMPLE_PHONE, SAMPLE_CARD, SAMPLE_ADDRESS, SAMPLE_FREE_TEXT, "boom for"):
        assert forbidden not in blob

    assert exported.status.status_code == StatusCode.ERROR
    assert exported.status.description == REDACTED
    assert len(exported.events) == 1
    ev = exported.events[0]
    assert ev.name == "exception"
    assert ev.attributes["exception.type"] == "RuntimeError"
    assert ev.attributes["exception.message"] == REDACTED
    assert ev.attributes["exception.stacktrace"] == REDACTED


def test_span_sanitizes_links_and_unknown_tool_or_node_span_names():
    provider, tracer, capture = _make_tracing_harness()
    with tracer.start_as_current_span(c.SPAN_REQUEST) as parent:
        parent_ctx = parent.get_span_context()

    link = Link(
        context=parent_ctx,
        attributes={
            "customer.email": SAMPLE_EMAIL,
            "raw_note": SAMPLE_FREE_TEXT,
            c.ATTR_TOOL_NAME: "get_order",
        },
    )
    with tracer.start_as_current_span(f"orderpilot.tool.{SAMPLE_EMAIL}", links=[link]):
        pass
    with tracer.start_as_current_span("orderpilot.node.custom_evil_node"):
        pass

    provider.force_flush()
    _, tool_span, node_span = capture.spans
    assert tool_span.name == "orderpilot.tool.unknown"
    assert node_span.name == "orderpilot.node.unknown"
    assert len(tool_span.links) == 1
    link_attrs = dict(tool_span.links[0].attributes or {})
    assert link_attrs == {c.ATTR_TOOL_NAME: "get_order"}
    assert SAMPLE_EMAIL not in _serialized(tool_span)
    assert SAMPLE_FREE_TEXT not in _serialized(tool_span)


def test_mcp_trace_propagation_preserved(monkeypatch):
    provider, tracer, capture = _make_tracing_harness()
    monkeypatch.setattr(telemetry, "tracer", tracer)
    corr_id = uuid.uuid4().hex

    with tracer.start_as_current_span(c.SPAN_REQUEST) as root:
        root_ctx = root.get_span_context()
        carrier = telemetry.inject_trace_context()
        assert "traceparent" in carrier

        # Simulate MCP hop restoring context inside another execution scope.
        with telemetry.attached_trace_context(carrier):
            with tracer.start_as_current_span(c.SPAN_TOOL.format(tool="get_order")):
                telemetry.record_tool("get_order", True, None, 1, 0.012)

    provider.force_flush()
    assert len(capture.spans) == 2
    child, exported_root = capture.spans
    assert exported_root.context.trace_id == root_ctx.trace_id
    assert child.context.trace_id == root_ctx.trace_id
    assert child.parent is not None
    assert child.parent.span_id == exported_root.context.span_id
    assert child.name == "orderpilot.tool.get_order"
    assert child.attributes[c.ATTR_TOOL_NAME] == "get_order"
    assert child.attributes[c.ATTR_TOOL_OUTCOME] == "ok"


def test_telemetry_helpers_emit_clean_spans_and_preserve_metrics(monkeypatch):
    provider, tracer, capture = _make_tracing_harness()
    reader = InMemoryMetricReader()
    meter_provider = MeterProvider(
        resource=sanitize_resource(Resource.create({"service.name": "orderpilot", "user.email": SAMPLE_EMAIL})),
        metric_readers=[reader],
    )
    meter = meter_provider.get_meter("orderpilot")
    monkeypatch.setattr(telemetry, "tracer", tracer)
    monkeypatch.setattr(telemetry.requests_total, "_instrument", meter.create_counter("orderpilot_requests"))
    monkeypatch.setattr(telemetry.request_duration, "_instrument", meter.create_histogram("orderpilot_request_duration_seconds"))
    monkeypatch.setattr(telemetry.tool_calls_total, "_instrument", meter.create_counter("orderpilot_tool_calls"))
    monkeypatch.setattr(telemetry.tool_duration, "_instrument", meter.create_histogram("orderpilot_tool_duration_seconds"))
    monkeypatch.setattr(telemetry.llm_tokens_total, "_instrument", meter.create_counter("orderpilot_llm_tokens"))
    monkeypatch.setattr(telemetry.llm_duration, "_instrument", meter.create_histogram("orderpilot_llm_duration_seconds"))
    monkeypatch.setattr(telemetry.escalations_total, "_instrument", meter.create_counter("orderpilot_escalations"))
    monkeypatch.setattr(telemetry.approvals_total, "_instrument", meter.create_counter("orderpilot_approvals"))
    monkeypatch.setattr(telemetry.guard_blocks_total, "_instrument", meter.create_counter("orderpilot_guard_blocks"))

    corr_id = uuid.uuid4().hex

    @telemetry.traced_node("decide_next_step")
    def step(state):
        with telemetry.llm_span("deepseek-flash", "deepseek", "v3") as usage:
            usage(100, 25)
        with tracer.start_as_current_span(c.SPAN_TOOL.format(tool="get_order")):
            telemetry.record_tool("get_order", True, None, 1, 0.05)

    step({"correlation_id": corr_id, "step_count": 1, "prompt_version": "v3"})

    # Safe metric calls + adversarial/PII metric calls
    telemetry.requests_total.add(1, {"intent": "track_order", "outcome": "answer", "customer_id": "CUS-100"})
    telemetry.requests_total.add(1, {"intent": SAMPLE_EMAIL, "outcome": SAMPLE_PHONE, "message": SAMPLE_FREE_TEXT})
    telemetry.request_duration.record(0.42, {"outcome": "answer", "order_id": "ORD-1001"})
    telemetry.tool_calls_total.add(1, {"tool": SAMPLE_CARD, "outcome": "bogus", "error_code": SAMPLE_ADDRESS, "args": SAMPLE_FREE_TEXT})
    telemetry.tool_duration.record(0.05, {"tool": SAMPLE_PHONE})
    telemetry.llm_tokens_total.add(10, {"model": SAMPLE_FREE_TEXT, "direction": SAMPLE_EMAIL})
    telemetry.llm_duration.record(0.2, {"model": SAMPLE_EMAIL})
    telemetry.escalations_total.add(1, {"reason": "low_confidence", "email": SAMPLE_EMAIL})
    telemetry.escalations_total.add(1, {"reason": SAMPLE_FREE_TEXT})
    telemetry.approvals_total.add(1, {"decision": "approved", "approval_id": "APR-12345678"})
    telemetry.approvals_total.add(1, {"decision": SAMPLE_CARD})
    telemetry.guard_blocks_total.add(1, {"guard": "input_instruction_override", "payload": SAMPLE_FREE_TEXT})
    telemetry.guard_blocks_total.add(1, {"guard": SAMPLE_EMAIL})

    provider.force_flush()
    metrics_by_name = _metric_points(reader)
    all_metrics_json = json.dumps(
        {name: [p["attrs"] for p in pts] for name, pts in metrics_by_name.items()}
    )
    for forbidden in (SAMPLE_EMAIL, SAMPLE_PHONE, SAMPLE_CARD, SAMPLE_ADDRESS, SAMPLE_FREE_TEXT, "CUS-100", "ORD-1001", "APR-12345678"):
        assert forbidden not in all_metrics_json

    assert {"intent": "track_order", "outcome": "answer"} in [p["attrs"] for p in metrics_by_name["orderpilot_requests"]]
    assert {"intent": "unknown", "outcome": "escalate"} in [p["attrs"] for p in metrics_by_name["orderpilot_requests"]]
    assert {"outcome": "answer"} in [p["attrs"] for p in metrics_by_name["orderpilot_request_duration_seconds"]]
    assert {"tool": "get_order", "outcome": "ok", "error_code": "none"} in [p["attrs"] for p in metrics_by_name["orderpilot_tool_calls"]]
    assert {"tool": "unknown", "outcome": "error", "error_code": "none"} in [p["attrs"] for p in metrics_by_name["orderpilot_tool_calls"]]
    assert {"tool": "get_order"} in [p["attrs"] for p in metrics_by_name["orderpilot_tool_duration_seconds"]]
    assert {"tool": "unknown"} in [p["attrs"] for p in metrics_by_name["orderpilot_tool_duration_seconds"]]
    assert {"model": "deepseek-flash", "direction": "input"} in [p["attrs"] for p in metrics_by_name["orderpilot_llm_tokens"]]
    assert {"model": "deepseek-flash", "direction": "output"} in [p["attrs"] for p in metrics_by_name["orderpilot_llm_tokens"]]
    assert {"model": "unknown", "direction": "output"} in [p["attrs"] for p in metrics_by_name["orderpilot_llm_tokens"]]
    assert {"model": "deepseek-flash"} in [p["attrs"] for p in metrics_by_name["orderpilot_llm_duration_seconds"]]
    assert {"model": "unknown"} in [p["attrs"] for p in metrics_by_name["orderpilot_llm_duration_seconds"]]
    assert {"reason": "low_confidence"} in [p["attrs"] for p in metrics_by_name["orderpilot_escalations"]]
    assert {"reason": "agent_decision"} in [p["attrs"] for p in metrics_by_name["orderpilot_escalations"]]
    assert {"decision": "approved"} in [p["attrs"] for p in metrics_by_name["orderpilot_approvals"]]
    assert {"decision": "rejected"} in [p["attrs"] for p in metrics_by_name["orderpilot_approvals"]]
    assert {"guard": "input_instruction_override"} in [p["attrs"] for p in metrics_by_name["orderpilot_guard_blocks"]]
    assert {"guard": "other"} in [p["attrs"] for p in metrics_by_name["orderpilot_guard_blocks"]]

    # Verify traced spans preserved operational metadata.
    names = [s.name for s in capture.spans]
    assert names == ["orderpilot.llm", "orderpilot.tool.get_order", "orderpilot.node.decide_next_step"]
    llm_exported = capture.spans[0]
    assert llm_exported.attributes[c.ATTR_LLM_INPUT_TOKENS] == 100
    assert llm_exported.attributes[c.ATTR_LLM_OUTPUT_TOKENS] == 25
    assert llm_exported.attributes[c.ATTR_LLM_LATENCY_MS] >= 0


def test_metric_measurement_validation_drops_invalid_and_preserves_types(monkeypatch):
    reader = InMemoryMetricReader()
    meter_provider = MeterProvider(
        resource=sanitize_resource(Resource.create({"service.name": "orderpilot"})),
        metric_readers=[reader],
    )
    meter = meter_provider.get_meter("orderpilot")

    counter_calls: list[tuple[int | float, dict]] = []
    hist_calls: list[tuple[int | float, dict]] = []

    real_counter = meter.create_counter("orderpilot_guard_blocks")
    real_hist = meter.create_histogram("orderpilot_request_duration_seconds")

    class _SpyCounter:
        def add(self, amount, attributes):
            counter_calls.append((amount, dict(attributes)))
            real_counter.add(amount, attributes)

    class _SpyHistogram:
        def record(self, amount, attributes):
            hist_calls.append((amount, dict(attributes)))
            real_hist.record(amount, attributes)

    monkeypatch.setattr(telemetry.guard_blocks_total, "_instrument", _SpyCounter())
    monkeypatch.setattr(telemetry.request_duration, "_instrument", _SpyHistogram())

    # Invalid measurements must never be forwarded or create data points.
    for bad in (-1, -0.5, float("nan"), float("inf"), float("-inf"), True, False):
        telemetry.guard_blocks_total.add(bad, {"guard": "loop_guard"})
        telemetry.request_duration.record(bad, {"outcome": "answer"})

    assert counter_calls == []
    assert hist_calls == []
    assert _metric_points(reader) == {}

    # Valid int and float measurements are forwarded with their original types preserved.
    telemetry.guard_blocks_total.add(0, {"guard": "loop_guard"})
    telemetry.guard_blocks_total.add(3, {"guard": "loop_guard"})
    telemetry.guard_blocks_total.add(1.5, {"guard": "loop_guard"})
    telemetry.request_duration.record(0, {"outcome": "answer"})
    telemetry.request_duration.record(2, {"outcome": "answer"})
    telemetry.request_duration.record(0.25, {"outcome": "answer"})

    assert [type(v) for v, _ in counter_calls] == [int, int, float]
    assert [v for v, _ in counter_calls] == [0, 3, 1.5]
    assert [type(v) for v, _ in hist_calls] == [int, int, float]
    assert [v for v, _ in hist_calls] == [0, 2, 0.25]

    metrics_by_name = _metric_points(reader)
    assert metrics_by_name["orderpilot_guard_blocks"][0]["attrs"] == {"guard": "loop_guard"}
    assert metrics_by_name["orderpilot_guard_blocks"][0]["dp"].value == pytest.approx(4.5)
    assert metrics_by_name["orderpilot_request_duration_seconds"][0]["attrs"] == {"outcome": "answer"}
    assert metrics_by_name["orderpilot_request_duration_seconds"][0]["dp"].count == 3


def test_logs_are_redacted_allowlisted_and_linked_to_the_trace():
    import logging

    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor

    from app.observability.sanitizer import SanitizingLogProcessor

    exporter = InMemoryLogRecordExporter()
    logs = LoggerProvider()
    logs.add_log_record_processor(SanitizingLogProcessor(SimpleLogRecordProcessor(exporter)))
    log = logging.getLogger("orderpilot.test.logs")
    handler = LoggingHandler(level=logging.INFO, logger_provider=logs)
    log.addHandler(handler)
    tracer = TracerProvider().get_tracer("t")
    try:
        with tracer.start_as_current_span("chat") as span:
            log.warning("refund for %s card %s at %s", SAMPLE_EMAIL, SAMPLE_CARD, SAMPLE_ADDRESS,
                        extra={"customer_email": SAMPLE_EMAIL})
            trace_id = span.get_span_context().trace_id
            try:
                raise ValueError(f"lookup failed for {SAMPLE_PHONE}")
            except ValueError:
                log.exception("tool error")
    finally:
        log.removeHandler(handler)

    first, second = (r.log_record for r in exporter.get_finished_logs())
    dumped = json.dumps([str(first.body), dict(first.attributes), str(second.body), dict(second.attributes)])
    for secret in (SAMPLE_EMAIL, SAMPLE_CARD, SAMPLE_ADDRESS, SAMPLE_PHONE):
        assert secret not in dumped
    assert REDACTED in str(first.body)
    assert "customer_email" not in first.attributes  # `extra` fields are not on the allowlist
    assert second.attributes["exception.type"] == "ValueError"
    assert first.trace_id == trace_id and second.trace_id == trace_id  # Loki -> Tempo link
