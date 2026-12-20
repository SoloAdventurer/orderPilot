# Drift detection (PSI + KS)

**Code:** [`evals/drift/drift.py`](../../evals/drift/drift.py) · **Tests:** `tests/test_compare_drift.py` · **Results:** [`20261218T202951Z_drift_…_phases`](../../evals/results/20261218T202951Z_drift_20261218T101618Z_sim_seed7_deepseek-flash_phases/report.md), [`20261218T202951Z_drift_eval-dev_vs_…`](../../evals/results/20261218T202951Z_drift_eval-dev_vs_20261218T101618Z_sim_seed7_deepseek-flash/report.md) (git `dba8df4`)

## Method

| Feature | Test | Why this feature |
|---|---|---|
| Request scenario mix (input) | PSI, categorical | What customers ask for, independent of the agent. Separates "the traffic changed" from "the agent changed". |
| Classified intent | PSI, categorical (`none` = the agent never called `finish`) | The rubric's suggested feature; also moves when the agent starts failing. |
| Request length (characters) | Two-sample KS + PSI on 10 baseline-quantile bins | Long or short inputs stress the context budget and the injection guard. |
| Outcome | PSI, categorical | Escalation and approval rates feed the alerts and staffing. |
| Tool error per turn | PSI on {error, ok} | Dependency health as the customer saw it. |

- **PSI** = Σ (current_i − baseline_i) · ln(current_i / baseline_i), empty bins floored at 10⁻⁴. Thresholds: < 0.10 stable, 0.10–0.25 moderate, > 0.25 significant.
- **KS**: largest gap between the two empirical CDFs; p-value from the asymptotic Kolmogorov distribution. Drift when p < 0.05.
- Only counts and lengths are used, never message text, so the drift job needs no personal data.

## Run 1: phases of the seeded simulator run (positive and negative control)

Baseline = 153 customer turns of the `baseline` phase; current = the `incident` phase (70% of sessions with injected tool faults, 101 turns) and the `recovery` phase (148 turns). Same seed, same scenario weights, same model (`deepseek-flash`) and prompt (`v3`): simulator run `20261218T101618Z_sim_seed7_deepseek-flash`.

```bash
python -m evals.drift.drift --sim-run simulator/runs/20261218T101618Z_sim_seed7_deepseek-flash
```

| Comparison | Scenario PSI (input) | Intent PSI | Length KS D (p) | Length PSI | Outcome PSI | Tool-error PSI | Flagged |
|---|---|---|---|---|---|---|---|
| baseline → incident | 0.125 (moderate) | **0.761** (significant) | 0.070 (p = 0.92) | 0.096 (stable) | **0.388** (significant) | **0.890** (significant) | intent, outcome, tool error |
| baseline → recovery | 0.057 (stable) | 0.107 (moderate) | 0.059 (p = 0.95) | 0.062 (stable) | 0.033 (stable) | 0.004 (stable) | nothing |

**Reading it.** The detector fires on the incident and goes quiet in recovery, as it should:

- Request length and scenario mix barely move: the customers asked for the same things. The scenario PSI of 0.125 in the incident is sampling noise on 101 turns (no single scenario moved by more than 10 points).
- The classified-intent drift is almost all one bin: `none` rose from 7% to 39% of turns (PSI contribution 0.53 of 0.76). Those are turns where the faulty tools made the graph escalate before the model called `finish`. So intent PSI here measures **agent health**, not traffic change; the input-side scenario PSI is what shows the traffic itself was stable. Monitoring both avoids mistaking an outage for a change in customer behaviour.
- Outcome drift is the escalation rate (31% → 56%) and fewer approval requests (6.5% → 1%).

## Run 2: eval set vs simulator traffic (is the eval set representative?)

Baseline = the 49 customer messages in the dev eval cases, with their **expected** intents; current = all 402 simulator turns with the **classified** intent.

```bash
python -m evals.drift.drift --sim-run simulator/runs/20261218T101618Z_sim_seed7_deepseek-flash --baseline-eval dev
```

| Feature | Result |
|---|---|
| Scenario PSI | **0.387** (significant): the eval set has 16% tracking vs 41% in traffic, and over-weights cancellations (24% vs 14%), complaints and edge cases |
| Intent PSI | **1.404** (significant), mostly the `none` bin (0% vs 15%) plus fewer cancellations and human requests |
| Length KS | D = 0.208, p = 0.040: drift. Median message is similar, but the eval set has more very short (< 23 chars) and very long (≥ 100 chars) messages; simulator messages cluster at 30–50 characters |
| Length PSI | 0.962 (significant), same cause; on 49 baseline messages the quantile bins are coarse, so this number is less reliable than the KS result |

**Reading it.** This is expected and mostly intentional: the eval set over-samples the hard cases (≥ 20% edge/adversarial by design) and the simulator's templates are narrower than real customers. Two actions follow:
1. Report eval metrics **per scenario** as well as overall, because the overall number weights tracking far less than production does.
2. The simulator's message templates are too uniform in length; M1 could add very short and long variants so the live traffic covers what the eval set tests.

## Limits

- Both runs use simulated traffic; there is no real production baseline yet.
- Intent and outcome come from the agent, so they mix input drift with agent behaviour (see Run 1). The scenario feature is only available where the request type is known (simulator plans, eval cases); in production it would need a separate classifier or sampling with human labels.
- Thresholds are the common PSI convention, not tuned on this system.
