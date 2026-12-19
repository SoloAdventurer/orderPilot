"""Telemetry naming contract and strict allowlists.

Every span, attribute, and metric in the app uses these names so dashboards and
alerts (M3) match what the code emits (M1, M2).

Security rule: never put raw message text, names, emails, phone numbers,
addresses, payment data, or arbitrary customer-controlled identifiers in
telemetry. `sanitizer.py` enforces the allowlists below at export/record time.
"""

from __future__ import annotations

import re

# ---- span names
SPAN_REQUEST = "orderpilot.request"
SPAN_NODE = "orderpilot.node.{node}"        # e.g. orderpilot.node.classify_request
SPAN_TOOL = "orderpilot.tool.{tool}"        # e.g. orderpilot.tool.get_order
SPAN_LLM = "orderpilot.llm"
SPAN_RETRIEVAL = "orderpilot.retrieval"
SPAN_APPROVAL = "orderpilot.approval"
SPAN_ESCALATION = "orderpilot.escalation"

# ---- span attributes
ATTR_SESSION_ID = "orderpilot.session_id"          # opaque ID, not PII
ATTR_CORRELATION_ID = "orderpilot.correlation_id"
ATTR_NODE = "orderpilot.node"
ATTR_INTENT = "orderpilot.intent"
ATTR_OUTCOME = "orderpilot.outcome"
ATTR_TOOL_NAME = "orderpilot.tool.name"
ATTR_TOOL_OUTCOME = "orderpilot.tool.outcome"      # "ok" | "error"
ATTR_TOOL_ERROR_CODE = "orderpilot.tool.error_code"
ATTR_TOOL_ATTEMPT = "orderpilot.tool.attempt"
ATTR_PROMPT_VERSION = "orderpilot.prompt_version"
ATTR_APP_VERSION = "orderpilot.app_version"
ATTR_VARIANT = "orderpilot.variant"                # "primary" | "shadow" | A/B arm
ATTR_STEP_COUNT = "orderpilot.step_count"
ATTR_RETRIEVAL_K = "orderpilot.retrieval.k"
ATTR_RETRIEVAL_SOURCES = "orderpilot.retrieval.source_ids"
ATTR_LLM_LATENCY_MS = "orderpilot.llm.latency_ms"
# OpenTelemetry GenAI semantic conventions
ATTR_LLM_SYSTEM = "gen_ai.system"
ATTR_LLM_MODEL = "gen_ai.request.model"
ATTR_LLM_INPUT_TOKENS = "gen_ai.usage.input_tokens"
ATTR_LLM_OUTPUT_TOKENS = "gen_ai.usage.output_tokens"

# ---- Prometheus metrics
METRIC_REQUESTS = "orderpilot_requests_total"                 # labels: intent, outcome
METRIC_REQUEST_DURATION = "orderpilot_request_duration_seconds"  # labels: outcome
METRIC_TOOL_CALLS = "orderpilot_tool_calls_total"             # labels: tool, outcome, error_code
METRIC_TOOL_DURATION = "orderpilot_tool_duration_seconds"     # labels: tool
METRIC_LLM_TOKENS = "orderpilot_llm_tokens_total"             # labels: model, direction
METRIC_LLM_DURATION = "orderpilot_llm_duration_seconds"       # labels: model
METRIC_ESCALATIONS = "orderpilot_escalations_total"           # labels: reason
METRIC_APPROVALS = "orderpilot_approvals_total"               # labels: decision
METRIC_GUARD_BLOCKS = "orderpilot_guard_blocks_total"         # labels: guard

# ---- value allowlists (kept in sync with enums in app/agent/state.py, app/tools/schemas.py,
# app/agent/llm.py, app/agent/graph.py, and app/security/guards.py)

ALLOWED_INTENTS = frozenset({
    "track_order",
    "cancel_order",
    "refund_request",
    "missing_delivery",
    "policy_question",
    "request_human",
    "out_of_scope",
    "unknown",
})

ALLOWED_OUTCOMES = frozenset({
    "answer",
    "clarify",
    "request_approval",
    "execute_action",
    "escalate",
    "decline",
})

ALLOWED_TOOL_OUTCOMES = frozenset({"ok", "error"})

ALLOWED_TOOL_NAMES = frozenset({
    "get_order",
    "get_tracking_status",
    "search_policy",
    "check_cancellation_eligibility",
    "check_refund_eligibility",
    "create_support_case",
    "request_cancellation",
    "issue_simulated_refund",
})

ALLOWED_ERROR_CODES = frozenset({
    "ORDER_NOT_FOUND",
    "CUSTOMER_SCOPE_VIOLATION",
    "INVALID_ARGUMENT",
    "POLICY_NOT_FOUND",
    "TOOL_TIMEOUT",
    "DEPENDENCY_UNAVAILABLE",
    "APPROVAL_REQUIRED",
    "ACTION_NOT_ALLOWED",
    "none",
})

ALLOWED_LLM_SYSTEMS = frozenset({"anthropic", "deepseek", "scripted", "openai", "unknown"})

ALLOWED_LLM_MODELS = frozenset({
    "claude-opus-5-5",
    "claude-sonnet-5-5",
    "claude-haiku-4-5",
    "claude-opus-5",
    "claude-fable-5-1",
    "deepseek-v4-pro",
    "deepseek-flash",
    "scripted",
    "unknown",
})

ALLOWED_TOKEN_DIRECTIONS = frozenset({"input", "output"})

ALLOWED_ESCALATION_REASONS = frozenset({
    "repeated_tool_failure",
    "low_confidence",
    "agent_decision",
})

ALLOWED_APPROVAL_DECISIONS = frozenset({
    "requested",
    "approved",
    "rejected",
    "superseded",
    "expired",
})

ALLOWED_GUARD_LABELS = frozenset({
    # graph / tool validation guards
    "ignored",
    "approval_required",
    "action_not_allowed",
    "loop_guard",
    "tool_limit",
    "invalid_argument",
    "approval_proposal",
    "policy_passage",
    # input guards (app/security/guards.py INJECTION_PATTERNS)
    "input_instruction_override",
    "input_role_play",
    "input_fake_system_message",
    "input_forged_tool_or_approval",
    "input_prompt_extraction",
    "input_output_dictation",
    # output guards (app/security/guards.py screen_output)
    "output_prompt_leak",
    "output_unverified_action_claim",
    "output_tool_name",
    "output_foreign_email",
    "output_policy_unverified",
    # safe bounded fallback
    "other",
})

ALLOWED_NODES = frozenset({
    "load_session_context",
    "decide_next_step",
    "validate_action",
    "run_tools",
    "request_approval",
    "await_approval",
    "execute_action",
    "create_escalation",
    "compose_response",
})

ALLOWED_VARIANTS = frozenset({"primary", "shadow", "control", "treatment"})

ALLOWED_EXACT_SPAN_NAMES = frozenset({
    SPAN_REQUEST,
    SPAN_LLM,
    SPAN_RETRIEVAL,
    SPAN_APPROVAL,
    SPAN_ESCALATION,
})

# ---- strict format patterns for non-enum approved attributes

SESSION_ID_RE = re.compile(r"^SES-[0-9a-f]{12}$")
CORRELATION_ID_RE = re.compile(r"^[0-9a-f]{32}$")
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,31}$")
POLICY_SOURCE_ID_RE = re.compile(r"^[a-z0-9-]+@v\d+(?:#\d{1,3})?$")
SERVICE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
DEPLOYMENT_ENV_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
SDK_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
EXCEPTION_TYPE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,127}$")
EVENT_NAME_RE = re.compile(r"^[a-z][a-z0-9._-]{0,63}$")

# ---- approved span attribute keys
ALLOWED_SPAN_ATTRIBUTE_KEYS = frozenset({
    ATTR_SESSION_ID,
    ATTR_CORRELATION_ID,
    ATTR_NODE,
    ATTR_INTENT,
    ATTR_OUTCOME,
    ATTR_TOOL_NAME,
    ATTR_TOOL_OUTCOME,
    ATTR_TOOL_ERROR_CODE,
    ATTR_TOOL_ATTEMPT,
    ATTR_PROMPT_VERSION,
    ATTR_APP_VERSION,
    ATTR_VARIANT,
    ATTR_STEP_COUNT,
    ATTR_RETRIEVAL_K,
    ATTR_RETRIEVAL_SOURCES,
    ATTR_LLM_LATENCY_MS,
    ATTR_LLM_SYSTEM,
    ATTR_LLM_MODEL,
    ATTR_LLM_INPUT_TOKENS,
    ATTR_LLM_OUTPUT_TOKENS,
})

# ---- approved resource attribute keys
ALLOWED_RESOURCE_ATTRIBUTE_KEYS = frozenset({
    "service.name",
    "service.version",
    "service.instance.id",
    "deployment.environment",
    "telemetry.sdk.name",
    "telemetry.sdk.language",
    "telemetry.sdk.version",
})

# ---- metric label allowlists & safe bounded fallbacks
# Every metric label MUST be in this map; unknown keys are dropped and invalid
# values are replaced by the fallback below so cardinality stays strictly bounded.
METRIC_LABELS: dict[str, dict[str, tuple[frozenset[str], str]]] = {
    METRIC_REQUESTS: {
        "intent": (ALLOWED_INTENTS, "unknown"),
        "outcome": (ALLOWED_OUTCOMES, "escalate"),
    },
    METRIC_REQUEST_DURATION: {
        "outcome": (ALLOWED_OUTCOMES, "escalate"),
    },
    METRIC_TOOL_CALLS: {
        "tool": (ALLOWED_TOOL_NAMES, "unknown"),
        "outcome": (ALLOWED_TOOL_OUTCOMES, "error"),
        "error_code": (ALLOWED_ERROR_CODES, "none"),
    },
    METRIC_TOOL_DURATION: {
        "tool": (ALLOWED_TOOL_NAMES, "unknown"),
    },
    METRIC_LLM_TOKENS: {
        "model": (ALLOWED_LLM_MODELS, "unknown"),
        "direction": (ALLOWED_TOKEN_DIRECTIONS, "output"),
    },
    METRIC_LLM_DURATION: {
        "model": (ALLOWED_LLM_MODELS, "unknown"),
    },
    METRIC_ESCALATIONS: {
        "reason": (ALLOWED_ESCALATION_REASONS, "agent_decision"),
    },
    METRIC_APPROVALS: {
        "decision": (ALLOWED_APPROVAL_DECISIONS, "rejected"),
    },
    METRIC_GUARD_BLOCKS: {
        "guard": (ALLOWED_GUARD_LABELS, "other"),
    },
}
