"""Telemetry naming contract. Every span/metric in the app uses these names so
dashboards and alerts (M3) match what the code emits (M1, M2).

Never put raw message text, names, emails, addresses or payment data in attributes.
"""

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
# OpenTelemetry GenAI semantic conventions
ATTR_LLM_SYSTEM = "gen_ai.system"
ATTR_LLM_MODEL = "gen_ai.request.model"
ATTR_LLM_INPUT_TOKENS = "gen_ai.usage.input_tokens"
ATTR_LLM_OUTPUT_TOKENS = "gen_ai.usage.output_tokens"

# ---- Prometheus metrics
METRIC_REQUESTS = "orderpilot_requests_total"                 # labels: intent, outcome
METRIC_REQUEST_DURATION = "orderpilot_request_duration_seconds"
METRIC_TOOL_CALLS = "orderpilot_tool_calls_total"             # labels: tool, outcome, error_code
METRIC_TOOL_DURATION = "orderpilot_tool_duration_seconds"     # labels: tool
METRIC_LLM_TOKENS = "orderpilot_llm_tokens_total"             # labels: model, direction
METRIC_LLM_DURATION = "orderpilot_llm_duration_seconds"       # labels: model
METRIC_ESCALATIONS = "orderpilot_escalations_total"           # labels: reason
METRIC_APPROVALS = "orderpilot_approvals_total"               # labels: decision
METRIC_GUARD_BLOCKS = "orderpilot_guard_blocks_total"         # labels: guard
