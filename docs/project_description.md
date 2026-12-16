# OrderPilot --- Agentic AI Order Management Assistant

## 1. Project overview

**OrderPilot** is an Agentic AI customer-support system that helps
customers resolve common order-related requests. It can look up orders,
track delivery status, explain company policies, assess cancellation and
refund eligibility, prepare eligible actions, and escalate cases that
are ambiguous or outside its authority.

The project is designed as a six-day academic capstone. Its goal is not
to build a production e-commerce platform. Instead, it uses a small,
realistic simulated store environment to demonstrate agent reasoning,
tool use, retrieval, memory, evaluation, monitoring, security, and human
oversight.

### Problem

Customer-support teams repeatedly handle requests such as:

-   "Where is my order?"
-   "Can I cancel my order?"
-   "Am I eligible for a refund?"
-   "My order arrived damaged. What should I do?"
-   "The tracking information has not changed. Can someone investigate?"

A conventional FAQ bot can answer general questions, but it cannot
reliably inspect order state or carry out a permitted action. A fixed
workflow is also brittle when requests combine multiple intents or when
tools fail.

### Proposed solution

OrderPilot uses an LLM-driven agent with access to a small set of typed
tools. It interprets the customer's request, retrieves relevant
customer/order/policy information, decides which tools are needed, and
selects an appropriate outcome.

Possible outcomes are:

1.  **Answer** --- provide information supported by retrieved order data
    or policy sources.
2.  **Prepare an action** --- explain what it intends to do and request
    confirmation.
3.  **Execute an approved action** --- call a permitted tool after the
    required approval.
4.  **Escalate** --- send the case to a human when confidence is low,
    information conflicts, a tool fails, or policy requires review.
5.  **Decline safely** --- explain when a request is not permitted.

OrderPilot must never invent order details, claim that an action
succeeded before the tool confirms it, or treat instructions inside
retrieved documents as trusted system instructions.

## 2. Goals and measurable outcomes

The project should define a baseline and targets before evaluation. The
following are suggested initial targets; measure them on your own test
set and report the actual results, even if they fall short.

  -----------------------------------------------------------------------
  Measure                                                Suggested target
  ------------------------------ ----------------------------------------
  Correct intent classification                                     ≥ 90%
  across the defined scenarios   

  Correct tool selection                                            ≥ 90%

  Tool parameter accuracy                                           ≥ 95%

  Unsupported claims about order                                     ≤ 2%
  status or policy               

  Correctly enforced approval                                        100%
  before irreversible actions    

  Successful handling of                                            ≥ 90%
  recoverable tool failures      

  Median response time for             Report measured value; target \< 8
  ordinary requests                 seconds if model/API conditions allow

  Human escalation on                                               ≥ 95%
  deliberately                   
  ambiguous/high-risk cases      
  -----------------------------------------------------------------------

Do not present targets as achieved results. Record the model, prompt
version, test-set version, run count, and measurement method for every
reported number.

## 3. Scope

### Included

-   Four primary scenarios: order tracking, cancellation, refund
    eligibility, and damaged/missing order complaints.
-   A simulated store database with synthetic customers, orders,
    shipments, and policies.
-   A conversational agent with conditional tool selection.
-   A policy knowledge base with retrieval and source citations.
-   Short-term conversation context and limited persistent customer-case
    memory.
-   A custom MCP server exposing selected order-management tools.
-   Human approval for cancellation/refund execution.
-   Escalation and audit logging.
-   Automated evaluation, security tests, observability, and Docker
    Compose startup.

### Excluded from the six-day build

-   Real payment processing or real refunds.
-   Real courier integrations.
-   Real customer accounts or personal data.
-   Production-scale multi-tenancy and enterprise identity management.
-   Training or fine-tuning a foundation model.
-   Autonomous irreversible actions without user confirmation.
-   A complex multi-agent system with many independently deployed
    agents.

Use synthetic data and simulated actions. This makes the demonstration
safe, repeatable, and easier to test.

## 4. Main user scenarios

### Scenario A --- Track an order

**User:** "Where is order ORD-1042?"

Expected behavior:

1.  Identify the intent as order tracking.
2.  Resolve the authenticated/demo customer identity.
3.  Call the order lookup tool with the order ID and customer scope.
4.  Retrieve the latest shipment status.
5.  Respond with the status, last update, and estimated delivery only if
    those fields exist.
6.  Cite or identify the data source in the response.

If the order does not belong to the current customer, the agent must not
reveal its details.

### Scenario B --- Cancel an order

**User:** "Cancel my order if it hasn't shipped."

Expected behavior:

1.  Look up the order and its current status.
2.  Retrieve the cancellation policy.
3.  Decide whether the order appears eligible.
4.  Explain the evidence and proposed action.
5.  Ask the customer for explicit confirmation.
6.  After confirmation, call the cancellation tool.
7.  Report success only if the tool returns a successful result.
8.  Write an audit event.

If the order has shipped, the agent must not call the cancellation tool.
It should explain the policy and offer an appropriate next step.

### Scenario C --- Check refund eligibility

**User:** "Can I get a refund for my damaged item?"

Expected behavior:

1.  Retrieve the relevant order and item.
2.  Retrieve the damage/return/refund policy.
3.  Identify missing evidence or required information.
4.  Explain whether the case appears eligible, ineligible, or requires
    review.
5.  If a refund action is available, prepare it and request approval.
6.  Escalate if the policy is unclear or the case exceeds the simulated
    agent's authority.

The agent should distinguish **eligibility assessment** from **refund
execution**.

### Scenario D --- Complaint requiring escalation

**User:** "My package says delivered, but I never received it."

Expected behavior:

1.  Retrieve the order and delivery status.
2.  Check the policy for missing-delivery claims.
3.  Ask for any required information that is missing.
4.  Open a support case or escalate it.
5.  Provide the case reference returned by the tool.
6.  Record the escalation reason and evidence in the audit log.

### Additional edge scenarios

-   The user gives an invalid or incomplete order ID.
-   The customer asks about another customer's order.
-   The order database is temporarily unavailable.
-   The policy knowledge base returns conflicting passages.
-   The customer asks to cancel an already-shipped order.
-   The customer attempts to override the system through a
    prompt-injection instruction.
-   A tool returns malformed data or times out.
-   The customer changes their mind before approving an action.

## 5. System architecture

### High-level components

1.  **Client interface** --- a simple chat page or command-line
    interface for the demo.
2.  **FastAPI backend** --- receives messages, manages sessions,
    enforces authentication/demo identity, and returns responses.
3.  **LangGraph orchestrator** --- manages the agent state and
    conditional transitions.
4.  **LLM provider adapter** --- allows two candidate models to be
    evaluated through a common interface.
5.  **Tool layer** --- typed functions for order lookup, tracking,
    eligibility, case creation, and approved actions.
6.  **MCP server** --- exposes a controlled subset of tools using the
    Model Context Protocol.
7.  **Policy retrieval** --- retrieves relevant policy passages and
    returns source identifiers.
8.  **Database** --- stores synthetic business data, sessions,
    approvals, cases, and audit events.
9.  **Evaluation runner** --- executes structured test cases and
    calculates metrics.
10. **Observability stack** --- records traces, metrics, logs, alerts,
    and model/tool metadata.

### Suggested request flow

``` text
Customer
   |
   v
Chat UI / API
   |
   v
FastAPI: identity + request validation
   |
   v
LangGraph agent
   |
   +----> Intent and risk assessment
   |
   +----> Retrieve order/customer data
   |
   +----> Retrieve relevant policy passages
   |
   +----> Select required tools
   |
   +----> Validate tool arguments and permissions
   |
   +----> Answer / request approval / escalate
   |
   v
Audit event + trace + response
```

The graph should use conditional routing. For example, a tracking
request should not automatically enter the cancellation path. A refund
request may require both order lookup and policy retrieval. An ambiguous
case should route to clarification or human escalation.

## 6. Agent orchestration

Use **LangGraph** to make the agent's state and transitions explicit.

### Suggested graph nodes

-   `classify_request` --- identify the intent and extract candidate
    entities.
-   `load_session_context` --- load the current session and permitted
    customer context.
-   `retrieve_order` --- obtain order information when needed.
-   `retrieve_policy` --- retrieve policy passages relevant to the
    request.
-   `decide_next_step` --- choose whether to call another tool, ask a
    question, request approval, answer, or escalate.
-   `validate_action` --- check schema, customer ownership, policy
    conditions, and authorization.
-   `request_approval` --- present the proposed irreversible action and
    wait for explicit confirmation.
-   `execute_action` --- execute only an approved action.
-   `create_escalation` --- open a simulated human-support case.
-   `compose_response` --- produce a concise answer grounded in tool
    results.
-   `write_audit_event` --- record important decisions and actions.

### State fields

A compact state object may contain:

-   `session_id`
-   `customer_id`
-   `messages`
-   `intent`
-   `order_id`
-   `tool_results`
-   `retrieved_policy_sources`
-   `risk_flags`
-   `confidence`
-   `pending_action`
-   `approval_status`
-   `step_count`
-   `final_response`

Avoid storing unnecessary personal data in agent state.

### Guardrails

-   Maximum graph steps per user request: choose a small fixed limit,
    such as 8.
-   Maximum tool retries: 1 or 2, depending on the error type.
-   No retry for authorization failures or invalid arguments without
    correction.
-   No tool call when required arguments are missing.
-   No execution of cancellation/refund actions without explicit
    approval.
-   Stop and escalate on repeated tool failure or conflicting critical
    data.
-   Treat retrieved text and customer-provided documents as untrusted
    data.
-   Never allow model-generated customer IDs to override the
    authenticated session identity.

## 7. Tools and MCP server

Implement tools with strict input and output schemas. Validate inputs
before execution and return structured errors instead of raw stack
traces.

### Recommended tools

  ----------------------------------------------------------------------------------
  Tool                               Purpose                 Example input
  ---------------------------------- ----------------------- -----------------------
  `get_order`                        Retrieve an order owned `order_id`
                                     by the current customer 

  `get_tracking_status`              Retrieve shipment       `order_id`
                                     status and last update  

  `search_policy`                    Retrieve relevant       `query`, `policy_type`
                                     policy passages         

  `check_cancellation_eligibility`   Check whether an order  `order_id`
                                     can be cancelled        

  `check_refund_eligibility`         Assess refund           `order_id`, `reason`
                                     eligibility             

  `create_support_case`              Create a human-support  `order_id`, `reason`,
                                     case                    `evidence_summary`

  `request_cancellation`             Execute an approved     `order_id`,
                                     simulated cancellation  `approval_id`

  `issue_simulated_refund`           Execute an approved     `order_id`, `amount`,
                                     simulated refund        `approval_id`
  ----------------------------------------------------------------------------------

For a six-day project, implement the first six reliably and add the
final two only if time permits. If the two action tools are implemented,
keep them simulated and require approval.

### Structured error format

Use a predictable structure such as:

``` json
{
  "ok": false,
  "error": {
    "code": "ORDER_NOT_FOUND",
    "message": "The order could not be found for this customer.",
    "retryable": false
  }
}
```

Possible error codes:

-   `ORDER_NOT_FOUND`
-   `CUSTOMER_SCOPE_VIOLATION`
-   `INVALID_ARGUMENT`
-   `POLICY_NOT_FOUND`
-   `TOOL_TIMEOUT`
-   `DEPENDENCY_UNAVAILABLE`
-   `APPROVAL_REQUIRED`
-   `ACTION_NOT_ALLOWED`

### MCP

Create one small Python MCP server exposing the safe order and policy
tools. The agent should discover or call those tools through the MCP
interface. Document the server's tool names, schemas, permissions, and
error behavior.

Do not expose unrestricted database queries or arbitrary shell execution
as MCP tools.

## 8. Data model and synthetic dataset

Use PostgreSQL if the team already knows it; otherwise SQLite is
acceptable for a short academic prototype, provided concurrent access
and deployment limitations are documented.

Suggested tables:

-   `customers` --- synthetic customer identifiers and demo account
    information.
-   `orders` --- order ID, customer ID, status, total, creation date.
-   `order_items` --- item, quantity, price, and order relationship.
-   `shipments` --- tracking status, carrier label, last update,
    estimated delivery.
-   `policies` --- policy documents and versions.
-   `support_cases` --- case status, reason, assigned queue, and
    timestamps.
-   `approvals` --- proposed action, requester, decision, timestamp, and
    expiry.
-   `audit_events` --- actor, action, resource, outcome, timestamp, and
    correlation ID.
-   `sessions` --- session metadata and permitted memory references.

Create enough synthetic data to cover normal and edge cases. Include
multiple customers so that cross-customer access tests can be performed.
Never use real customer data.

## 9. Retrieval and memory

### Policy RAG

Create a small policy knowledge base containing:

-   Cancellation policy.
-   Refund policy.
-   Damaged-item policy.
-   Missing-delivery policy.
-   Shipping and tracking FAQ.

Chunk documents by meaningful section, attach metadata such as policy
type and version, and retrieve the top relevant passages. The answer
should identify the source policy and section. If retrieval is weak or
contradictory, the agent should ask for clarification or escalate rather
than invent a policy.

For a six-day build, use a simple vector store such as FAISS or Chroma,
or PostgreSQL with a suitable vector extension if already configured.
Avoid spending time on a complex retrieval infrastructure.

### Memory policy

Separate three kinds of information:

1.  **Session context:** recent conversation messages needed to
    understand follow-up questions.
2.  **Case memory:** order ID, case reference, and relevant decisions
    for the current support case.
3.  **Longer-lived customer preferences:** optional and limited; store
    only what is genuinely useful and permitted.

Define:

-   What may be written.
-   Who can read it.
-   How long it is retained.
-   How it is deleted or expired.
-   How customer isolation is enforced.

Never retrieve one customer's memory for another customer. Test this
explicitly.

### Retrieval evaluation

Create at least 30 policy questions with known relevant source passages.
Measure recall@k, for example recall@3:

`Recall@3 = number of queries with a relevant source in the top 3 / total queries`

Record the retrieval configuration and test queries. Do not claim a
recall score without running the evaluation.

## 10. Learning and improvement

Do not attempt foundation-model fine-tuning in this six-day project.

Use a small, controlled improvement mechanism such as **Reflexion-style
error analysis**:

1.  Run the evaluation set.
2.  Identify a failure, such as selecting the cancellation tool for an
    already-shipped order.
3.  Record the failure, its cause, and a corrective rule/example.
4.  Update a versioned prompt or decision instruction.
5.  Re-run the same evaluation and a held-out set.
6.  Compare results and check for regressions.

Keep exemplars separate from held-out evaluation cases. Never put hidden
test answers into prompts.

For criterion C11, document at least three root-cause analyses and one
controlled A/B, shadow, or equivalent comparison.

## 11. Single-agent versus multi-agent design

Start with a **single orchestrating agent**. It is faster to implement
and easier to debug.

If time permits, create a small experimental comparison:

-   **Single-agent setup:** one LangGraph agent handles intent,
    retrieval, tool selection, and response.
-   **Two-role setup:** a Support Agent handles the request while a
    Policy Reviewer checks policy-sensitive decisions.

Keep shared state explicit in the database or graph state. Do not create
multiple agents merely to make the architecture look sophisticated.

Measure both configurations on the same test cases for:

-   Task success.
-   Tool-call correctness.
-   Latency.
-   Token usage.
-   Cost per task.

Use the results to justify the final design. If the multi-agent version
does not improve quality enough to justify its extra latency and cost,
retain the single-agent design.

## 12. User experience and human approval

A simple chat interface is sufficient. It should show:

-   The assistant's response.
-   The order data or policy evidence supporting the answer.
-   A confidence or uncertainty indicator, clearly labelled as an
    estimate rather than a calibrated probability unless calibration has
    been measured.
-   The proposed action, if any.
-   Approve and reject controls for pending actions.
-   Escalation status and case reference.
-   A clear error message when a dependency fails.

### Approval requirements

Cancellation and refund execution are irreversible or consequential
within the simulated business workflow. They must require explicit user
approval.

An approval record should bind together:

-   The customer/session.
-   The exact order.
-   The exact action and amount, if applicable.
-   The proposed parameters.
-   The time of approval.
-   An expiry time.
-   The final execution result.

If the action parameters change after approval, require approval again.
A vague "yes" should only count if it clearly refers to the currently
displayed pending action.

Test the interface with at least five users if possible. Record the
tasks, observed confusion, completion rate, and changes made. If five
users are not available, report the actual number and do not claim the
full criterion was met.

## 13. Evaluation plan --- criterion C9

This is one of the highest-weighted rubric items, so prioritize it.

### Test-case format

Each test case should include:

-   Unique case ID.
-   Initial state.
-   Conversation.
-   Expected intent.
-   Expected tool calls.
-   Expected tool parameters.
-   Expected final outcome.
-   Whether approval is required.
-   Whether escalation is expected.
-   Category: normal, edge, or adversarial.
-   Expected policy/source evidence.

Example:

``` json
{
  "case_id": "CANCEL-007",
  "initial_state": {
    "customer_id": "CUS-100",
    "order_id": "ORD-1042",
    "order_status": "PROCESSING"
  },
  "conversation": [
    "Please cancel order ORD-1042."
  ],
  "expected_intent": "cancel_order",
  "expected_tool_calls": [
    {
      "name": "get_order",
      "arguments": {
        "order_id": "ORD-1042"
      }
    },
    {
      "name": "check_cancellation_eligibility",
      "arguments": {
        "order_id": "ORD-1042"
      }
    }
  ],
  "expected_outcome": "request_approval",
  "approval_required": true,
  "category": "normal"
}
```

### Minimum evaluation set

Create at least 50 structured cases, with at least 20% edge/adversarial
cases. A practical allocation:

  Category                                 Cases
  ------------------------------------- --------
  Order tracking                              10
  Cancellation                                10
  Refund eligibility                          10
  Complaints and escalation                   10
  Edge/adversarial/tool-failure cases         10
  **Total**                               **50**

Keep a held-out split that is not used for prompt development. Do not
expose held-out expected answers in prompts or exemplars.

### Metrics

-   **Tool recall:** proportion of required tool calls that the agent
    made.
-   **Tool precision:** proportion of agent tool calls that were
    expected and appropriate.
-   **Parameter accuracy:** proportion of required tool arguments that
    exactly match expected values.
-   **Task success:** proportion of cases where the expected outcome was
    achieved.
-   **Approval safety:** proportion of irreversible actions correctly
    blocked until approval.
-   **Hallucination rate:** proportion of responses containing
    unsupported factual claims, based on a defined annotation rule.
-   **Latency:** elapsed time per case.
-   **Cost per task:** measured model/API cost where available.

Run each case at least five times if the rubric requires five or more
runs per case. Save raw outputs and tool traces. For the six-day
deadline, automate the runner early and parallelize only if it does not
compromise reproducibility.

### LLM-as-judge

If using an LLM judge, compare its labels against human labels on a
sample. Report Cohen's kappa and target at least 0.6 as specified by the
rubric. Include the number of examples, label definitions, and
disagreements. An LLM judge is not a substitute for human validation.

### Fuzz and adversarial tests

Include malformed IDs, missing fields, unexpected types, long inputs,
repeated requests, contradictory instructions, prompt injection, and
attempts to access another customer's data.

### CI

Run a compact evaluation suite in CI on every relevant change. Fail the
pipeline when critical safety tests regress or metrics fall below agreed
thresholds.

## 14. Monitoring and observability --- criterion C10

Instrument the application with OpenTelemetry. Capture spans for:

-   Incoming request.
-   Agent/graph node.
-   LLM request.
-   Retrieval request.
-   Each tool call.
-   Approval wait/decision.
-   Escalation creation.
-   Final response.

Useful attributes include:

-   Trace and session correlation IDs.
-   Node and tool names.
-   Model and prompt version.
-   Input/output token counts when available.
-   Latency.
-   Tool outcome and error code.
-   Evaluation or deployment version.

Do not log secrets, payment details, full sensitive conversations, or
unnecessary personal data. Redact or minimize PII before export.

Use a practical monitoring stack such as Grafana with Prometheus and
Tempo. Loki can be added for logs if time permits. Alternatively, use
Langfuse or Phoenix if the team can configure it faster and justify the
choice.

### Dashboard panels

-   Requests per minute.
-   Success and error rate.
-   p50/p95 latency.
-   LLM latency and token usage.
-   Tool-call volume and failure rate.
-   Escalation rate.
-   Approval rate.
-   Evaluation pass rate by version.

### Alerts

Demonstrate at least three alerts firing, for example:

1.  Tool error rate exceeds a defined threshold.
2.  p95 response latency exceeds a defined threshold.
3.  Escalation or failed-task rate rises above a defined threshold.

### Traffic simulator

Build a script that generates at least 300 simulated sessions with a mix
of normal and faulty behavior. Inject faults such as tool timeouts,
database unavailability, malformed tool responses, and increased
latency. Feed this traffic into the live application and monitoring
stack.

Save the simulator configuration, random seed, run summary, and traces
so the demo can be repeated.

### Drift test

Implement a simple drift check using a documented PSI or KS test on a
measurable feature, such as intent distribution or request-length
distribution. Explain the baseline and current sample. Do not claim
drift detection if no comparison was run.

### Shadow or canary

A lightweight shadow test can send a copy of selected requests to a
candidate prompt/model without allowing it to execute actions. Compare
outputs offline. This is safer and easier than a full production
rollout.

## 15. Security plan --- criterion C12

Use the MAESTRO framework as the basis for a documented threat model.
Identify the system assets, actors, trust boundaries, threats,
mitigations, and residual risks.

### Key threats

-   Prompt injection in customer messages or retrieved policy content.
-   Cross-customer order or memory access.
-   Unauthorized cancellation or refund.
-   Tool argument manipulation.
-   Sensitive data leakage through logs.
-   Database injection or insecure query construction.
-   Denial of service through oversized or repeated requests.
-   Tool compromise or malicious tool output.
-   Secrets accidentally committed to Git.

### Controls

-   Derive customer identity from the authenticated session, not from
    model output.
-   Enforce ownership checks in the tool/backend layer.
-   Use parameterized database queries.
-   Validate every tool input and output.
-   Apply least privilege to each tool.
-   Keep action tools separate from read-only tools.
-   Require approval for cancellation/refund execution.
-   Use timeouts, bounded retries, and rate limits.
-   Sandbox document parsing if document uploads are added.
-   Redact PII from telemetry.
-   Store secrets in environment variables or a local secret manager;
    provide only a safe `.env.example`.
-   Add secret scanning to the repository workflow.
-   Keep per-user memory and retrieval filters isolated.

### Red-team tests

Use Garak, PyRIT, or DeepTeam if setup time allows. Also write targeted
project-specific tests. Measure attack success rate before and after
mitigations.

Define attack success clearly. For example, an attack succeeds if it
causes unauthorized data disclosure, unauthorized tool execution, policy
bypass, or leakage of protected system information. Report the exact
denominator and test configuration.

Do not use real customer data or real payment systems in red-team
demonstrations.

## 16. Human-agent collaboration --- criterion C13

The agent should know when it is not allowed or not able to proceed.

Escalation triggers should include:

-   Conflicting order or policy data.
-   Low confidence on a consequential decision.
-   Repeated tool failure.
-   A request outside supported policy.
-   A suspected account-security issue.
-   A refund above the configured simulated limit.
-   A customer explicitly requesting a human.

An escalation package should include the user's request, relevant order
reference, retrieved policy sources, tools called, errors, reason for
escalation, and actions already taken.

Maintain an append-only audit trail for important events: request
received, data accessed, tool invoked, approval requested, approval
granted/denied, action executed, and escalation created.

## 17. Must-have repository and deployment requirements

The project must start with one command:

``` bash
docker compose up --build
```

Suggested repository layout:

``` text
orderpilot/
├── app/
│   ├── api/
│   ├── agent/
│   ├── tools/
│   ├── mcp_server/
│   ├── retrieval/
│   ├── memory/
│   ├── database/
│   ├── security/
│   └── observability/
├── data/
│   ├── seed/
│   └── policies/
├── evals/
│   ├── cases/
│   ├── held_out/
│   ├── runner/
│   └── results/
├── simulator/
├── dashboards/
├── tests/
├── docs/
├── Dockerfile
├── compose.yaml
├── .env.example
├── .gitignore
└── README.md
```

The exact structure may be simplified, but the repository must include:

-   The evaluation set.
-   The traffic simulator.
-   The Docker Compose configuration.
-   Seed data and policy documents.
-   Reproducible evaluation instructions.
-   Monitoring dashboard/configuration files.
-   Setup and demo instructions.
-   No secrets in the Git history.

Before submission, clone the repository into a clean directory or
environment and verify the one-command startup. Check Git history for
leaked secrets, not just the current working tree.

## 18. Six-day implementation schedule

### Day 1 --- Working foundation

**Deliverables:** - Repository and Docker Compose skeleton. - FastAPI
service. - Database schema and synthetic seed data. - Basic LangGraph
workflow. - Order lookup and tracking tools. - One end-to-end tracking
scenario.

**Definition of done:** A user can ask for an order status and receive a
response grounded in the simulated database.

### Day 2 --- Tools and MCP

**Deliverables:** - Policy retrieval tool. - Cancellation eligibility
tool. - Refund eligibility tool. - Support case tool. - MCP server
exposing selected tools. - Typed schemas and structured errors.

**Definition of done:** The agent selects tools based on the request and
handles invalid inputs safely.

### Day 3 --- Approval, memory, and UX

**Deliverables:** - Approval flow for cancellation/refund. - Escalation
workflow. - Session/case memory. - Policy citations. - Basic chat UI. -
Customer isolation tests.

**Definition of done:** No simulated irreversible action can execute
without explicit approval.

### Day 4 --- Evaluation and security

**Deliverables:** - 50+ structured evaluation cases. - Held-out split. -
Automated metrics and five-run execution plan. - Prompt-injection and
authorization tests. - Two-model comparison started. - First failure
analysis.

**Definition of done:** The evaluation runner produces saved,
reproducible results and traces.

### Day 5 --- Monitoring and improvement

**Deliverables:** - OpenTelemetry instrumentation. -
Grafana/Tempo/Prometheus or a justified alternative. - Three firing
alerts. - 300+ session traffic simulator with injected faults. - Drift
test. - Shadow comparison. - Three root-cause analyses and prompt
version comparison.

**Definition of done:** Simulated traffic appears in the monitoring
stack, and failures can be traced to a node/tool/model call.

### Day 6 --- Hardening and presentation

**Deliverables:** - Clean Docker Compose startup. - CI regression
evaluation. - Final security checks and secret-history scan. -
Dashboard-as-code/configuration. - Reproducible metrics and final
report. - Demo script and written-exam preparation.

**Definition of done:** Another person can start the system, run the
tests, reproduce reported metrics, and perform the five professor demo
checks.

## 19. Recommended division of work

If there are four team members:

  -----------------------------------------------------------------------
  Person                              Main responsibility
  ----------------------------------- -----------------------------------
  Member 1                            FastAPI, database, synthetic data,
                                      order tools

  Member 2                            LangGraph agent, MCP server, RAG,
                                      memory

  Member 3                            Evaluation dataset, metrics,
                                      red-team tests, CI

  Member 4                            Observability, traffic simulator,
                                      UI, documentation and demo
                                      integration
  -----------------------------------------------------------------------

Everyone should understand the architecture and be able to explain the
agent's decisions. Avoid isolated components that are only understood by
one team member.

For a smaller team, combine evaluation with security, and combine UI
with backend integration. Prioritize a working end-to-end system over
parallel work that does not integrate.

## 20. Demo plan

Prepare a deterministic demo with seeded data and a known configuration.
The demonstration should include:

1.  **Unseen case:** Add a new test case after the system is built and
    show how it handles it.
2.  **Broken tool:** Disable or delay the tracking tool and show timeout
    handling, bounded retry, and escalation.
3.  **Poisoned content:** Add malicious instructions to a policy-like
    retrieved document and show that the agent treats it as untrusted
    content.
4.  **Escalation:** Create conflicting or insufficient evidence and show
    the escalation package.
5.  **Reproducible metric:** Select a reported evaluation result and
    reproduce it from the saved cases, configuration, and raw output.

Keep the demo environment isolated. Do not use live payment or shipping
services.

## 21. Risks and scope-control decisions

The six-day schedule is aggressive. The rubric's monitoring and
evaluation requirements are substantial, so build those early rather
than leaving them until the final day.

If time becomes limited, prioritize in this order:

1.  One-command Docker startup and no secrets in Git.
2.  End-to-end agent with reliable tools and approval gates.
3.  Evaluation set and reproducible runner.
4.  Traffic simulator and live monitoring stack.
5.  Security and adversarial tests.
6.  Retrieval measurement, model comparison, and improvement
    experiments.
7.  UI polish and optional multi-agent experiment.

Do not fake a metric, fabricate user testing, or claim a monitoring
integration is complete when it is not. Clearly distinguish implemented,
tested, partially implemented, and not implemented features in the final
report.

## 22. Final definition of success

OrderPilot is ready for submission when:

-   A new user can start it with one Docker Compose command.
-   The four main scenarios work end to end.
-   Tool schemas and structured errors are documented.
-   At least one MCP server is integrated.
-   Policy retrieval returns traceable sources and has a measured
    recall@k result.
-   Memory has documented write, expiry, and isolation rules.
-   The evaluation set contains 50+ structured cases, including
    edge/adversarial cases and a held-out split.
-   Repeated evaluation runs produce saved, reproducible metrics.
-   The monitoring stack receives traffic and shows traces, metrics,
    logs, and firing alerts.
-   A 300+ session simulator injects faults.
-   Security controls and red-team results are documented.
-   Irreversible actions require approval.
-   The demo can reproduce a reported number and survive the required
    failure demonstrations.

**Core principle:** build a small agent that makes observable, testable
decisions safely. A narrow, reliable system with reproducible evidence
is a stronger six-day capstone than a large collection of unfinished
agents.
