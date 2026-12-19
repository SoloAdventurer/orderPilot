# Telemetry Privacy & Allowlists

OrderPilot exports OpenTelemetry traces and metrics through `app/observability/telemetry.py`.
Every exported span passes through `SanitizingSpanExporter` (`app/observability/sanitizer.py`), and every metric instrument is wrapped (`_SafeCounter` / `_SafeHistogram`) to enforce strict allowlists defined in `app/observability/conventions.py`.

## Protection model

1. **Primary defense — strict allowlists and validation:** Only explicitly approved attribute keys, metric label keys, resource keys, enum values, regex-validated identifiers, and bounded numeric values are allowed through. Everything else is dropped (or coerced to a bounded fallback for metric labels).
2. **Defense in depth — pattern-based PII detection:** Approved string values and span names are also checked against patterns for emails, phone numbers, payment-card numbers (Luhn and common 4-4-4-4 / 4-6-5 groupings), CVVs, street addresses, PO boxes, and token-like secrets.
3. **Immutable export-time sanitization:** `SanitizingSpanExporter` constructs a new `ReadableSpan` without mutating the SDK's span object. It preserves `trace_id`, `span_id`, `parent`, `kind`, `start_time`, `end_time`, `status.status_code`, and `instrumentation_scope`, so Tempo traces and MCP context propagation continue working.

## Approved span attributes (`conventions.ALLOWED_SPAN_ATTRIBUTE_KEYS`)

| Attribute | Validation rule |
|---|---|
| `orderpilot.session_id` | Regex `^SES-[0-9a-f]{12}$` (max 16 chars) |
| `orderpilot.correlation_id` | Regex `^[0-9a-f]{32}$` (max 32 chars) |
| `orderpilot.node` | Enum `ALLOWED_NODES` |
| `orderpilot.intent` | Enum `ALLOWED_INTENTS` |
| `orderpilot.outcome` | Enum `ALLOWED_OUTCOMES` |
| `orderpilot.tool.name` | Enum `ALLOWED_TOOL_NAMES` |
| `orderpilot.tool.outcome` | Enum `{"ok", "error"}` |
| `orderpilot.tool.error_code` | Enum `ALLOWED_ERROR_CODES` (excluding `"none"`) |
| `orderpilot.tool.attempt` | Integer `1..20` (bools rejected) |
| `orderpilot.prompt_version` | Regex `^[A-Za-z0-9][A-Za-z0-9._+-]{0,31}$` |
| `orderpilot.app_version` | Regex `^[A-Za-z0-9][A-Za-z0-9._+-]{0,31}$` |
| `orderpilot.variant` | Enum `ALLOWED_VARIANTS` |
| `orderpilot.step_count` | Integer `0..100` (bools rejected) |
| `orderpilot.retrieval.k` | Integer `1..50` (bools rejected) |
| `orderpilot.retrieval.source_ids` | Sequence of up to 20 policy IDs matching `^[a-z0-9-]+@v\d+(?:#\d{1,3})?$` |
| `orderpilot.llm.latency_ms` | Finite number `0..3_600_000` (bools rejected) |
| `gen_ai.system` | Enum `ALLOWED_LLM_SYSTEMS` |
| `gen_ai.request.model` | Enum `ALLOWED_LLM_MODELS` |
| `gen_ai.usage.input_tokens` | Integer `0..10_000_000` (bools rejected) |
| `gen_ai.usage.output_tokens` | Integer `0..10_000_000` (bools rejected) |

## Approved resource attributes (`conventions.ALLOWED_RESOURCE_ATTRIBUTE_KEYS`)

- `service.name` (`SERVICE_NAME_RE`, max 64 chars)
- `service.version`, `telemetry.sdk.version` (`VERSION_RE`, max 32 chars)
- `service.instance.id` (`SERVICE_NAME_RE`, max 64 chars)
- `deployment.environment` (`DEPLOYMENT_ENV_RE`, max 32 chars)
- `telemetry.sdk.name`, `telemetry.sdk.language` (`SDK_NAME_RE`, max 64 chars)

Any other resource attribute (for example injected via `OTEL_RESOURCE_ATTRIBUTES`) is dropped.

## Approved metric labels (`conventions.METRIC_LABELS`)

| Metric | Allowed labels | Invalid-value fallback |
|---|---|---|
| `orderpilot_requests_total` | `intent`, `outcome` | `unknown`, `escalate` |
| `orderpilot_request_duration_seconds` | `outcome` | `escalate` |
| `orderpilot_tool_calls_total` | `tool`, `outcome`, `error_code` | `unknown`, `error`, `none` |
| `orderpilot_tool_duration_seconds` | `tool` | `unknown` |
| `orderpilot_llm_tokens_total` | `model`, `direction` | `unknown`, `output` |
| `orderpilot_llm_duration_seconds` | `model` | `unknown` |
| `orderpilot_escalations_total` | `reason` | `agent_decision` |
| `orderpilot_approvals_total` | `decision` | `rejected` |
| `orderpilot_guard_blocks_total` | `guard` | `other` |

Unknown label keys are always dropped. Customer IDs, order IDs, session IDs, correlation IDs, tool arguments, and message text are never allowed as metric labels.

## What is redacted or dropped

- **Unknown span, event, link, or resource attributes:** dropped completely.
- **Approved attributes failing type, range, length, enum, regex, or PII checks:** dropped completely.
- **Span names:** only exact names in `ALLOWED_EXACT_SPAN_NAMES`, `orderpilot.tool.<allowed_tool>`, or `orderpilot.node.<allowed_node>` pass. Unknown tool/node names become `orderpilot.tool.unknown` / `orderpilot.node.unknown`; anything else becomes `orderpilot.span.redacted`.
- **Exception events:** `exception.type` is kept only if it matches `EXCEPTION_TYPE_RE` and contains no PII; `exception.escaped` is kept if boolean; `exception.message` and `exception.stacktrace` are replaced with `"[REDACTED]"`.
- **Other events:** event name must match `EVENT_NAME_RE` (otherwise `"redacted_event"`), and attributes pass through `sanitize_span_attributes`.
- **Span status descriptions:** non-empty descriptions (which OTel populates from exception messages) are replaced with `"[REDACTED]"`, while `status.status_code` is preserved.
- **Metric labels:** unknown keys are dropped; invalid or PII-matching values are replaced with the metric's bounded fallback.

## Limitations of pattern-based PII detection

Regex-based detection (`redact_pii` / `contains_pii`) is **not** a complete PII guarantee:
- Arbitrary names, order descriptions, informal addresses, non-standard phone numbers, and free-form customer messages will not reliably match regexes.
- That is why **allowlisting + strict enum/pattern validation** is the primary control: free-text fields and customer-controlled values must never be added to `ALLOWED_SPAN_ATTRIBUTE_KEYS`, `ALLOWED_RESOURCE_ATTRIBUTE_KEYS`, or `METRIC_LABELS`.
- Collector-level redaction in `observability/otel-collector.yaml` can be added as an additional layer, but it does not replace application-side allowlisting.

## How to add a new approved attribute or metric label safely

1. Confirm the field contains **no** customer free text, PII, credentials, or high-cardinality user/entity identifiers.
2. Add the constant to `app/observability/conventions.py` and define an explicit enum allowlist, strict regex, or tight numeric bound.
3. For span attributes: add the key to `ALLOWED_SPAN_ATTRIBUTE_KEYS` and add its validation branch in `sanitize_span_attribute()` in `app/observability/sanitizer.py`.
4. For metric labels: add the label to `METRIC_LABELS[metric]` with a finite allowlist and a safe fallback value.
5. Add a test in `tests/test_telemetry_pii.py` verifying that both valid values are exported and invalid/PII/oversized values are dropped or coerced via a capture exporter / `InMemoryMetricReader`.
