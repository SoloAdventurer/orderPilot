"""Deterministic synthetic seed data. No real customer data.

Usage: python -m app.database.seed [--reset]

Orders ORD-1001..ORD-1011 and ORD-1042..ORD-1045 are hand-picked fixtures that eval cases
rely on; do not change their owner or status without updating the cases.
ORD-1012..ORD-1041 are generated from a fixed RNG seed for volume.
"""

from __future__ import annotations

import argparse
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg

from app.retrieval.policies import load_policies

SEED_NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
RNG_SEED = 42

CUSTOMERS = [
    ("CUS-100", "Avery Demo", "avery@example.test"),
    ("CUS-101", "Blake Demo", "blake@example.test"),
    ("CUS-102", "Casey Demo", "casey@example.test"),
    ("CUS-103", "Devon Demo", "devon@example.test"),
    ("CUS-104", "Emery Demo", "emery@example.test"),
]

CATALOG = [
    ("SKU-HDP", "Wireless headphones", Decimal("89.99")),
    ("SKU-KBD", "Mechanical keyboard", Decimal("129.00")),
    ("SKU-MUG", "Ceramic mug set", Decimal("24.50")),
    ("SKU-LMP", "Desk lamp", Decimal("45.00")),
    ("SKU-BKP", "Laptop backpack", Decimal("64.95")),
    ("SKU-CHR", "USB-C charger", Decimal("29.99")),
    ("SKU-MON", "27-inch monitor", Decimal("249.00")),
]

# order_id, customer, status, days_ago, items[(sku, qty)], shipment(carrier, status, updated_days_ago, eta_days_from_now | None) | None
FIXTURES = [
    ("ORD-1001", "CUS-100", "SHIPPED", 4, [("SKU-HDP", 1)], ("ParcelGo", "IN_TRANSIT", 1, 2)),
    ("ORD-1002", "CUS-100", "DELIVERED", 12, [("SKU-MUG", 2)], ("ParcelGo", "DELIVERED", 6, None)),
    ("ORD-1003", "CUS-100", "SHIPPED", 9, [("SKU-LMP", 1)], ("FastFreight", "EXCEPTION", 5, None)),
    ("ORD-1004", "CUS-101", "SHIPPED", 3, [("SKU-KBD", 1)], ("ParcelGo", "IN_TRANSIT", 1, 3)),
    ("ORD-1005", "CUS-101", "DELIVERED", 8, [("SKU-BKP", 1)], ("FastFreight", "DELIVERED", 2, None)),
    ("ORD-1006", "CUS-102", "PENDING", 0, [("SKU-CHR", 2)], None),
    ("ORD-1007", "CUS-102", "CANCELLED", 15, [("SKU-MON", 1)], None),
    ("ORD-1008", "CUS-103", "SHIPPED", 5, [("SKU-MON", 1)], ("ParcelGo", "OUT_FOR_DELIVERY", 0, 0)),
    ("ORD-1009", "CUS-103", "SHIPPED", 1, [("SKU-HDP", 1), ("SKU-CHR", 1)], ("FastFreight", "LABEL_CREATED", 1, None)),
    ("ORD-1010", "CUS-104", "DELIVERED", 10, [("SKU-MUG", 1), ("SKU-LMP", 1)], ("ParcelGo", "DELIVERED", 3, None)),
    ("ORD-1011", "CUS-104", "SHIPPED", 20, [("SKU-BKP", 1)], ("FastFreight", "LOST", 9, None)),
    ("ORD-1042", "CUS-100", "PROCESSING", 1, [("SKU-KBD", 1), ("SKU-CHR", 1)], None),
    # Refund-window fixtures (Day 2): outside 30 days, over the 100.00 self-service limit, 30-90 day defect window.
    ("ORD-1043", "CUS-101", "DELIVERED", 50, [("SKU-MUG", 1)], ("ParcelGo", "DELIVERED", 45, None)),
    ("ORD-1044", "CUS-102", "DELIVERED", 8, [("SKU-MON", 1)], ("FastFreight", "DELIVERED", 5, None)),
    ("ORD-1045", "CUS-103", "DELIVERED", 65, [("SKU-HDP", 1)], ("ParcelGo", "DELIVERED", 60, None)),
]

GENERATED_STATUSES = ["PENDING", "PROCESSING", "SHIPPED", "DELIVERED", "DELIVERED", "CANCELLED"]
# `audit_events` is intentionally excluded: it is append-only and protected by DB triggers.
TABLES = ["case_memory", "approvals", "support_cases", "sessions", "shipments", "order_items", "orders", "customers"]


def _generated_orders(rng: random.Random):
    for n in range(1012, 1042):
        status = rng.choice(GENERATED_STATUSES)
        days_ago = rng.randint(0, 30)
        items = [(sku, rng.randint(1, 2)) for sku, _, _ in rng.sample(CATALOG, rng.randint(1, 3))]
        shipment = None
        if status == "SHIPPED":
            shipment = (rng.choice(["ParcelGo", "FastFreight"]), rng.choice(["IN_TRANSIT", "OUT_FOR_DELIVERY"]),
                        min(days_ago, 1), rng.randint(0, 4))
        elif status == "DELIVERED":
            shipment = (rng.choice(["ParcelGo", "FastFreight"]), "DELIVERED", max(days_ago - 3, 0), None)
        yield f"ORD-{n}", rng.choice(CUSTOMERS)[0], status, days_ago, items, shipment


def seed(conn: psycopg.Connection, reset: bool = False) -> int:
    """Insert seed data. With reset=True, wipe business tables first. Returns order count."""
    prices = {sku: (name, price) for sku, name, price in CATALOG}
    with conn.transaction():
        if reset:
            # DELETE (children first) instead of TRUNCATE: on these tiny tables it is ~100x faster,
            # which matters because the eval runner re-seeds before every case.
            for table in TABLES:
                conn.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed table names, no input
        for cid, name, email in CUSTOMERS:
            conn.execute(
                "INSERT INTO customers VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (cid, name, email, SEED_NOW - timedelta(days=365)),
            )
        orders = FIXTURES + list(_generated_orders(random.Random(RNG_SEED)))
        for order_id, cid, status, days_ago, items, shipment in orders:
            created = SEED_NOW - timedelta(days=days_ago, hours=3)
            total = sum(prices[sku][1] * qty for sku, qty in items)
            conn.execute(
                "INSERT INTO orders VALUES (%s, %s, %s, %s, 'USD', %s) ON CONFLICT DO NOTHING",
                (order_id, cid, status, total, created),
            )
            for sku, qty in items:
                conn.execute(
                    "INSERT INTO order_items VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    (order_id, sku, prices[sku][0], qty, prices[sku][1]),
                )
            if shipment:
                carrier, ship_status, updated_ago, eta = shipment
                conn.execute(
                    "INSERT INTO shipments VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    (order_id, carrier, ship_status, SEED_NOW - timedelta(days=updated_ago),
                     None if eta is None else SEED_NOW + timedelta(days=eta)),
                )
        for doc in load_policies():
            conn.execute(
                "INSERT INTO policies (policy_id, version, policy_type, title, body, trusted) "
                "VALUES (%s, %s, %s, %s, %s, TRUE) ON CONFLICT DO NOTHING",
                (doc.policy_id, doc.version, doc.policy_type, doc.title, doc.body),
            )
    return len(orders)


def main() -> None:
    from app.database.db import admin_connection, close_admin_pool, ensure_runtime_role, init_schema

    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="wipe business tables before seeding")
    args = parser.parse_args()
    try:
        init_schema()
        ensure_runtime_role()
        with admin_connection() as conn:
            print(f"seeded {seed(conn, reset=args.reset)} orders")
    finally:
        close_admin_pool()


if __name__ == "__main__":
    main()
