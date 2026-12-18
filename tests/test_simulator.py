from dataclasses import asdict

from app.tools.faults import parse_fault_header
from simulator.run import ORDERS, PHASES, plan_session

N = sum(count for _, count, *_ in PHASES)


def test_default_run_has_300_plus_sessions():
    assert N >= 300


def test_plans_are_deterministic_per_seed():
    assert [asdict(plan_session(7, i)) for i in range(50)] == [asdict(plan_session(7, i)) for i in range(50)]
    assert [asdict(plan_session(7, i)) for i in range(50)] != [asdict(plan_session(8, i)) for i in range(50)]


def test_faults_are_valid_headers_and_concentrated_in_incident_phase():
    plans = [plan_session(7, i) for i in range(N)]
    for plan in plans:
        if plan.fault:
            assert parse_fault_header(plan.fault), plan.fault
    rate = {name: sum(1 for p in plans if p.phase == name and p.fault) / count for name, count, *_ in PHASES}
    assert rate["incident"] > 3 * rate["baseline"]


def test_non_edge_sessions_use_the_customers_own_orders():
    for i in range(N):
        plan = plan_session(7, i)
        if plan.scenario != "edge":
            assert plan.order_id in {o for o, _ in ORDERS[plan.customer_id]}
