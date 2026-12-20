# Alerts shown firing

**Rules:** [`observability/alerts/orderpilot-alerts.yml`](../../../observability/alerts/orderpilot-alerts.yml) (promtool unit tests in `observability/alerts/tests/`) · **Capture script:** [`observability/alerts/capture_firing.py`](../../../observability/alerts/capture_firing.py)

## Run 20261220T171448Z

Simulator run: [`simulator/runs/20261220T170829Z_sim_seed7_deepseek-flash`](../../../simulator/runs/20261220T170829Z_sim_seed7_deepseek-flash/summary.json) (320 sessions, 402 turns, 0 HTTP errors, 77 faulted sessions; escalation 34.8% overall, 53.5% in the incident phase; p95 13.1 s overall, 22.0 s in the incident phase). Stack: `docker compose up --build` on branch `ali-evaluation`, deepseek-flash, prompt v4, guards on, fault injection on. Load: `make simulate` (`python -m simulator.run --seed 7`: 120 baseline sessions at a 10% fault rate, 80 incident sessions at 70%, 120 recovery sessions at 10%). The capture script polled `/api/v1/rules` every 15 s and saved the evidence once all three alerts were firing.

| Alert | Threshold (`for`) | Active since (UTC) | Value when captured | State |
|---|---|---|---|---|
| OrderPilotHighRequestP95Latency | request p95 > 5 s (2 m) | 17:09:00 | 16.0 s | firing |
| OrderPilotHighEscalationRate | escalations / requests > 20% (2 m) | 17:09:15 | 41.0% | firing |
| OrderPilotHighToolErrorRate | tool error ratio > 10%, ≥ 5 calls (1 m) | 17:13:45 | 15.3% | firing |

Latency and escalation fire during the baseline phase: p95 for a multi-step LLM turn is already above 5 s, and the simulator includes adversarial and missing-order sessions that are meant to escalate. The tool-error alert fires only once the incident phase pushes injected faults to 70% of sessions. That ordering is the signal the alert is meant to separate.

| File | Shows |
|---|---|
| [`prometheus_alerts.png`](20261220T171448Z/prometheus_alerts.png) | Prometheus `/alerts`: Firing (3), Pending (0), Inactive (0) |
| [`grafana_alert_rules.png`](20261220T171448Z/grafana_alert_rules.png) | Grafana Alerting → Alert rules: 3 rules, 3 firing (data-source-managed) |
| [`grafana_dashboard.png`](20261220T171448Z/grafana_dashboard.png) | `orderpilot-overview` dashboard during the run: request rate, outcomes, p95, tool errors, tokens |
| [`alerts.json`](20261220T171448Z/alerts.json), [`rules.json`](20261220T171448Z/rules.json) | Raw Prometheus API responses at capture time |

## Reproduce

```bash
docker compose up --build -d
set -a; . ./.env; set +a          # needs DEEPSEEK_API_KEY, ENABLE_FAULT_INJECTION=true, ADMIN_DATABASE_URL
make simulate &                   # about 20 minutes at concurrency 4
python -m observability.alerts.capture_firing --wait-firing 3
```
