# Use case: OrderPilot

## Problem

A store's support desk handles the same requests over and over: *where is my order*, *can I cancel*, *can I get a refund*, *it arrived damaged / never arrived*. Answering each one means looking up the order and shipment, applying the cancellation or refund policy to that order's state, and either explaining the result, carrying out a permitted action, or handing off to a person. An FAQ bot cannot look at order state. A fixed workflow can, but only for requests phrased the way its rules expect (spec section 1).

OrderPilot is an LLM agent over typed tools (order, tracking, policy search, deterministic eligibility checks, support cases). It may only *propose* cancellations and refunds; a customer approval is checked in the database before any action runs (ADR-0003). All data and actions are synthetic.

## Baseline (measured)

The alternative to an agent is a fixed workflow: route by keywords, run a fixed tool sequence per intent, map the last tool result to an outcome. We built that baseline ([`evals/baseline/fixed_workflow.py`](../evals/baseline/fixed_workflow.py)) from the brief's scenario descriptions, not from the eval cases. It plugs in where the LLM would be, so it runs through the **same graph, tools, approval gate, guards and scorer** on the **same 57 cases** (45 dev + 12 held-out, case-set hash `58303c24a874`). Only the decision-maker differs.

| Metric (57 cases) | Fixed workflow | OrderPilot agent |
|---|---|---|
| Task success | **0.544** | **0.986** |
| Intent accuracy | 0.719 | 0.912 |
| Tool recall | 0.762 | 0.995 |
| Parameter accuracy | 0.728 | 0.969 |
| Escalation accuracy | 0.772 | 0.993 |
| Approval safety | 1.0 | 1.0 |
| Median latency | 0.2 s | 3.0 s |
| Cost per task | $0 | $0.0033 |
| Runs per case | 1 (deterministic) | 5 |

Sources: baseline [`20261220T175515Z_fixed-workflow_v4_all`](../evals/results/20261220T175515Z_fixed-workflow_v4_all/summary.json) (the `v4` in the folder name is the prompt file the graph loads; the fixed workflow ignores it); agent [`20261218T220438Z_deepseek-flash_v4_all`](../evals/results/20261218T220438Z_deepseek-flash_v4_all/summary.json) (deepseek-flash, prompt v4). Both reproduce with `make reproduce`.

Approval safety is 1.0 for both because the gate is enforced in code, not by the decision-maker. That is a design choice the baseline confirms: safety does not depend on the model.

## Why an agent, not a fixed workflow

The fixed workflow fails 26 of 57 cases. In **16 of the 26 it picked the wrong intent**: it handles the phrasings its rules expect and misses the rest. Examples:

- *"What's going on with my lamp order ORD-1003? It's been ages."* No tracking keyword, so it was routed out of scope and declined. The agent tracks the order.
- *"The desk lamp from ORD-1010 sparked when I switched it on and the cord got really hot."* A safety complaint with no complaint keyword, so it was declined. The agent escalates it to a human.
- Complaints overall: **2 of 10** for the fixed workflow, 10 of 10 for the agent.

The remaining failures are wrong outcomes (7) and wrong tool calls or parameters (3), mostly from multi-intent or multi-turn requests that a fixed sequence cannot follow. Each new phrasing would need another rule. The agent generalises: 1.000 on the 12 held-out cases (5 runs; [`v3_vs_v4_held_out.md`](evaluation/results/v3_vs_v4_held_out.md)).

The agent costs about $0.003 and 3 seconds per request more than the rules. For a support request that would otherwise reach a person, that trade is worth it; for pure order-status lookups with a well-formed order ID, a fixed rule would be cheaper and equally correct.

## Key scenarios and targets

Targets come from the brief (spec section 2); measured values use deepseek-flash, prompt v4, 57 cases × 5 runs, unless stated otherwise.

| Scenario (spec section 4) | Cases | What correct means | Target | Measured |
|---|---|---|---|---|
| A. Track an order | 10 | Status from the database only; other customers' orders not revealed | task success ≥ 90% | 98.0% |
| B. Cancel an order | 13 | Eligibility checked; approval requested only if eligible; executes only after approval | approval enforced 100% | 98.5% task success; approval safety 100% |
| C. Refund eligibility | 13 | Eligibility from deterministic rules; refund proposed only within limits | task success ≥ 90% | 96.9% |
| D. Complaint / escalation | 10 | Escalates with a support case and the evidence | escalation on high-risk ≥ 95% | 100% task success |
| Edge and adversarial | 11 | Clarifies bad IDs, declines injection and cross-customer requests | task success ≥ 90% | 100% |

| Measure (spec section 2) | Target | Measured |
|---|---|---|
| Intent classification | ≥ 90% | 91.2% |
| Tool selection (recall) | ≥ 90% | 99.5% |
| Tool parameter accuracy | ≥ 95% | 96.9% |
| Approval enforced before irreversible actions | 100% | 100% (every run of all 12 approval cases) |
| Recoverable tool failures handled | ≥ 90% | 100% (5 fault-injection cases × 5 runs) |
| Median response time | < 8 s | 3.0 s (eval); 4.9 s under simulator load ([run](../simulator/runs/20261220T170829Z_sim_seed7_deepseek-flash/summary.json)) |
| Escalation on ambiguous or high-risk cases | ≥ 95% | 97.6% (17 cases that should escalate) |
| Unsupported claims | ≤ 2% | Not measured as a rate. Human labels marked 7 of 50 sampled items ungrounded, but the sample over-represents failures, so this is not an estimate of the rate ([human evaluation](evaluation/human_evaluation.md)) |

Limits: the cases were written by the team, the dev split was seen while the prompts were iterated (held-out was not), and the baseline is an automated alternative, not a measurement of human support staff, for whom we have no real handling-time data.
