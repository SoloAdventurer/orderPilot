"""Centralized PII protection and allowlist enforcement for OpenTelemetry data.

Primary defense: strict attribute/label allowlists + exact enum, pattern, type,
and length validation defined in `conventions.py`.
Defense in depth: pattern-based PII detection/redaction for emails, phone
numbers, payment-card numbers (Luhn and common groupings), street addresses,
CVVs, and token-like secrets.

NOTE: Pattern-based detection cannot guarantee detection of all free-form PII
(for example, arbitrary customer names or unstructured messages). Never add
free-text fields to the allowlists.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.trace import Link, Status, StatusCode

from app.observability import conventions as c

REDACTED = "[REDACTED]"
UNKNOWN_SPAN_NAME = "orderpilot.span.redacted"
UNKNOWN_TOOL_SPAN_NAME = "orderpilot.tool.unknown"
UNKNOWN_NODE_SPAN_NAME = "orderpilot.node.unknown"
MAX_ATTR_STRING_LEN = 128
MAX_RETRIEVAL_SOURCES = 20

# ---- Defense-in-depth PII patterns

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_CARD_GROUPED_RE = re.compile(
    r"(?<!\d)(?:\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{4}|\d{4}[ -]\d{6}[ -]\d{5})(?!\d)"
)
_CVV_RE = re.compile(r"\b(?:cvv|cvc|cid|security\s*code)\s*[:=#]?\s*\d{3,4}\b", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PHONE_E164_RE = re.compile(r"(?<!\w)\+\d{9,15}\b")
_PHONE_FORMATTED_RE = re.compile(
    r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)[\s.-]?|\d{2,4}[\s.-])\d{3,4}[\s.-]\d{3,4}(?!\w)"
)
_ADDRESS_RE = re.compile(
    r"\b\d{1,6}\s+(?:[A-Za-z0-9.'-]+\s+){1,4}"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Court|Ct|"
    r"Way|Parkway|Pkwy|Square|Sq|Place|Pl|Circle|Cir|Terrace|Ter|Highway|Hwy|Crescent|Cres|Close|Trail|Trl|"
    r"Alley|Row|Plaza)\.?"
    r"(?:\s*,?\s*(?:Apt|Apartment|Suite|Ste|Unit|#)\s*[A-Za-z0-9-]+)?\b",
    re.IGNORECASE,
)
_PO_BOX_RE = re.compile(r"\bP\.?\s*O\.?\s*Box\s+\d+\b", re.IGNORECASE)
_SECRET_RE = re.compile(r"\b(?:Bearer\s+[A-Za-z0-9._~+/=-]{8,}|sk-[A-Za-z0-9_-]{16,})\b")

_ALLOWED_TOOL_ERROR_CODES = c.ALLOWED_ERROR_CODES - {"none"}


def _luhn_valid(digits: str) -> bool:
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _replace_card(match: re.Match[str]) -> str:
    raw = match.group(0)
    digits = re.sub(r"[ -]", "", raw)
    if _luhn_valid(digits) or _CARD_GROUPED_RE.fullmatch(raw.strip()):
        return REDACTED
    return raw


def _replace_phone(match: re.Match[str]) -> str:
    raw = match.group(0)
    if _ISO_DATE_RE.fullmatch(raw.strip()):
        return raw
    return REDACTED


def redact_pii(text: str) -> str:
    """Redact common PII patterns from text as defense in depth."""
    out = _EMAIL_RE.sub(REDACTED, text)
    out = _SECRET_RE.sub(REDACTED, out)
    out = _CVV_RE.sub(REDACTED, out)
    out = _CARD_CANDIDATE_RE.sub(_replace_card, out)
    out = _ADDRESS_RE.sub(REDACTED, out)
    out = _PO_BOX_RE.sub(REDACTED, out)
    out = _PHONE_E164_RE.sub(REDACTED, out)
    out = _PHONE_FORMATTED_RE.sub(_replace_phone, out)
    return out


def contains_pii(text: str) -> bool:
    return redact_pii(text) != text


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _bounded_int(value: Any, low: int, high: int) -> int | None:
    if _is_int(value) and low <= value <= high:
        return value
    return None


def _bounded_float(value: Any, low: float, high: float) -> float | None:
    if _is_finite_number(value):
        num = float(value)
        if low <= num <= high:
            return num
    return None


def _enum_str(value: Any, allowed: frozenset[str]) -> str | None:
    if isinstance(value, str) and value in allowed and not contains_pii(value):
        return value
    return None


def _regex_str(value: Any, pattern: re.Pattern[str], max_len: int = MAX_ATTR_STRING_LEN) -> str | None:
    if (isinstance(value, str) and 0 < len(value) <= max_len
            and pattern.fullmatch(value) and not contains_pii(value)):
        return value
    return None


def _sanitize_sources(value: Any) -> tuple[str, ...] | None:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return None
    kept: list[str] = []
    for item in value[:MAX_RETRIEVAL_SOURCES]:
        clean = _regex_str(item, c.POLICY_SOURCE_ID_RE, max_len=64)
        if clean is not None:
            kept.append(clean)
    return tuple(kept) if kept else None


def sanitize_span_attribute(key: str, value: Any) -> Any:
    """Return a validated attribute value, or None to drop the attribute."""
    if key == c.ATTR_SESSION_ID:
        return _regex_str(value, c.SESSION_ID_RE, max_len=16)
    if key == c.ATTR_CORRELATION_ID:
        return _regex_str(value, c.CORRELATION_ID_RE, max_len=32)
    if key == c.ATTR_NODE:
        return _enum_str(value, c.ALLOWED_NODES)
    if key == c.ATTR_INTENT:
        return _enum_str(value, c.ALLOWED_INTENTS)
    if key == c.ATTR_OUTCOME:
        return _enum_str(value, c.ALLOWED_OUTCOMES)
    if key == c.ATTR_TOOL_NAME:
        return _enum_str(value, c.ALLOWED_TOOL_NAMES)
    if key == c.ATTR_TOOL_OUTCOME:
        return _enum_str(value, c.ALLOWED_TOOL_OUTCOMES)
    if key == c.ATTR_TOOL_ERROR_CODE:
        return _enum_str(value, _ALLOWED_TOOL_ERROR_CODES)
    if key == c.ATTR_TOOL_ATTEMPT:
        return _bounded_int(value, 1, 20)
    if key == c.ATTR_PROMPT_VERSION:
        return _regex_str(value, c.VERSION_RE, max_len=32)
    if key == c.ATTR_APP_VERSION:
        return _regex_str(value, c.VERSION_RE, max_len=32)
    if key == c.ATTR_VARIANT:
        return _enum_str(value, c.ALLOWED_VARIANTS)
    if key == c.ATTR_STEP_COUNT:
        return _bounded_int(value, 0, 100)
    if key == c.ATTR_RETRIEVAL_K:
        return _bounded_int(value, 1, 50)
    if key == c.ATTR_RETRIEVAL_SOURCES:
        return _sanitize_sources(value)
    if key == c.ATTR_LLM_LATENCY_MS:
        return _bounded_float(value, 0.0, 3_600_000.0)
    if key == c.ATTR_LLM_SYSTEM:
        return _enum_str(value, c.ALLOWED_LLM_SYSTEMS)
    if key == c.ATTR_LLM_MODEL:
        return _enum_str(value, c.ALLOWED_LLM_MODELS)
    if key == c.ATTR_LLM_INPUT_TOKENS:
        return _bounded_int(value, 0, 10_000_000)
    if key == c.ATTR_LLM_OUTPUT_TOKENS:
        return _bounded_int(value, 0, 10_000_000)
    # Unknown/unapproved attribute: always reject.
    return None


def sanitize_span_attributes(attributes: Mapping[str, Any] | None) -> dict[str, Any]:
    if not attributes:
        return {}
    clean: dict[str, Any] = {}
    for key, value in attributes.items():
        if key not in c.ALLOWED_SPAN_ATTRIBUTE_KEYS:
            continue
        sanitized = sanitize_span_attribute(key, value)
        if sanitized is not None:
            clean[key] = sanitized
    return clean


def sanitize_resource_attributes(attributes: Mapping[str, Any] | None) -> dict[str, Any]:
    if not attributes:
        return {}
    clean: dict[str, Any] = {}
    for key, value in attributes.items():
        if key not in c.ALLOWED_RESOURCE_ATTRIBUTE_KEYS:
            continue
        if key == "service.name":
            val = _regex_str(value, c.SERVICE_NAME_RE, max_len=64)
        elif key in ("service.version", "telemetry.sdk.version"):
            val = _regex_str(value, c.VERSION_RE, max_len=32)
        elif key == "service.instance.id":
            val = _regex_str(value, c.SERVICE_NAME_RE, max_len=64)
        elif key == "deployment.environment":
            val = _regex_str(value, c.DEPLOYMENT_ENV_RE, max_len=32)
        else:  # telemetry.sdk.name, telemetry.sdk.language
            val = _regex_str(value, c.SDK_NAME_RE, max_len=64)
        if val is not None:
            clean[key] = val
    return clean


def sanitize_resource(resource: Resource | None) -> Resource:
    if resource is None:
        return Resource(attributes={})
    return Resource(
        attributes=sanitize_resource_attributes(resource.attributes),
        schema_url=resource.schema_url,
    )


def sanitize_span_name(name: str) -> str:
    if not isinstance(name, str):
        return UNKNOWN_SPAN_NAME
    if name.startswith("orderpilot.tool."):
        tool = name.removeprefix("orderpilot.tool.")
        return name if tool in c.ALLOWED_TOOL_NAMES else UNKNOWN_TOOL_SPAN_NAME
    if name.startswith("orderpilot.node."):
        node = name.removeprefix("orderpilot.node.")
        return name if node in c.ALLOWED_NODES else UNKNOWN_NODE_SPAN_NAME
    if contains_pii(name):
        return UNKNOWN_SPAN_NAME
    if name in c.ALLOWED_EXACT_SPAN_NAMES:
        return name
    return UNKNOWN_SPAN_NAME


def sanitize_event(event: Event) -> Event:
    raw_name = event.name if isinstance(event.name, str) else ""
    if raw_name == "exception":
        attrs: dict[str, Any] = {}
        raw_attrs = event.attributes or {}
        exc_type = _regex_str(raw_attrs.get("exception.type"), c.EXCEPTION_TYPE_RE, max_len=128)
        if exc_type is not None:
            attrs["exception.type"] = exc_type
        # Never export exception messages or stack traces: they can carry customer PII or payloads.
        if "exception.message" in raw_attrs:
            attrs["exception.message"] = REDACTED
        if "exception.stacktrace" in raw_attrs:
            attrs["exception.stacktrace"] = REDACTED
        if isinstance(raw_attrs.get("exception.escaped"), bool):
            attrs["exception.escaped"] = raw_attrs["exception.escaped"]
        return Event(name="exception", attributes=attrs, timestamp=event.timestamp)

    event_name = _regex_str(raw_name, c.EVENT_NAME_RE, max_len=64) or "redacted_event"
    return Event(
        name=event_name,
        attributes=sanitize_span_attributes(event.attributes),
        timestamp=event.timestamp,
    )


def sanitize_link(link: Link) -> Link:
    return Link(context=link.context, attributes=sanitize_span_attributes(link.attributes))


def sanitize_status(status: Status) -> Status:
    # Preserve status_code; never export raw error descriptions (often exception messages).
    description = REDACTED if status.description else None
    return Status(status_code=status.status_code, description=description)


def sanitize_span(span: ReadableSpan) -> ReadableSpan:
    """Build a new sanitized ReadableSpan without mutating the SDK's span object."""
    return ReadableSpan(
        name=sanitize_span_name(span.name),
        context=span.context,
        parent=span.parent,
        resource=sanitize_resource(span.resource),
        attributes=sanitize_span_attributes(span.attributes),
        events=tuple(sanitize_event(e) for e in (span.events or ())),
        links=tuple(sanitize_link(link) for link in (span.links or ())),
        kind=span.kind,
        status=sanitize_status(span.status),
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


def sanitize_metric_labels(metric_name: str, attributes: Mapping[str, Any] | None) -> dict[str, str]:
    """Keep only allowlisted metric labels and coerce invalid values to bounded fallbacks."""
    spec = c.METRIC_LABELS.get(metric_name)
    if not spec or not attributes:
        return {}
    clean: dict[str, str] = {}
    for label, (allowed, fallback) in spec.items():
        if label not in attributes:
            continue
        raw = attributes[label]
        if isinstance(raw, str) and raw in allowed and not contains_pii(raw):
            clean[label] = raw
        else:
            clean[label] = fallback
    return clean


def validate_measurement(value: Any) -> int | float | None:
    """Return a non-negative finite int/float measurement, or None to drop it.

    Rejects booleans, NaN, positive/negative infinity, and negative values while
    preserving the original numeric type.
    """
    if not _is_finite_number(value) or value < 0:
        return None
    return value


class SanitizingSpanExporter(SpanExporter):
    """Wrap any SpanExporter so only sanitized, allowlisted span data is exported."""

    def __init__(self, wrapped: SpanExporter) -> None:
        self._wrapped = wrapped

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        sanitized = [sanitize_span(span) for span in spans]
        return self._wrapped.export(sanitized)

    def shutdown(self) -> None:
        self._wrapped.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._wrapped.force_flush(timeout_millis)


# Log records keep only these attributes (where in the code, and which exception type); message
# bodies and exception text are PII-redacted and length-capped.
LOG_ATTRIBUTE_ALLOWLIST = frozenset({"code.function.name", "code.line.number", "code.file.path", "exception.type"})
LOG_REDACTED_ATTRIBUTES = frozenset({"exception.message", "exception.stacktrace"})
MAX_LOG_BODY_LEN = 2000


class SanitizingLogProcessor:
    """Wrap a LogRecordProcessor so every log record is redacted before it is exported."""

    def __init__(self, wrapped: Any) -> None:
        self._wrapped = wrapped

    def on_emit(self, log_record: Any) -> None:
        record = log_record.log_record
        if record.body is not None:
            record.body = redact_pii(str(record.body))[:MAX_LOG_BODY_LEN]
        attrs = dict(record.attributes or {})
        record.attributes.clear()
        for key, value in attrs.items():
            if key in LOG_ATTRIBUTE_ALLOWLIST:
                record.attributes[key] = value
            elif key in LOG_REDACTED_ATTRIBUTES and isinstance(value, str):
                record.attributes[key] = redact_pii(value)[:MAX_LOG_BODY_LEN]
        self._wrapped.on_emit(log_record)

    def shutdown(self) -> None:
        self._wrapped.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._wrapped.force_flush(timeout_millis)
