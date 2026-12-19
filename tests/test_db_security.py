"""Database least-privilege role and append-only audit_events tests."""

from __future__ import annotations

import uuid
from dataclasses import replace
from unittest.mock import MagicMock

import psycopg
import pytest
from psycopg import sql

from app.config import get_settings
from app.database import db as db_module
from app.database.audit import write_audit_event
from app.database.db import admin_connection, connection, ensure_runtime_role, init_schema, ping
from app.database.roles import (
    RUNTIME_SEQUENCE_GRANTS,
    RUNTIME_TABLE_GRANTS,
    ensure_runtime_role as apply_runtime_role,
)

ALL_TABLES = (
    "customers",
    "orders",
    "order_items",
    "shipments",
    "policies",
    "support_cases",
    "approvals",
    "sessions",
    "case_memory",
    "audit_events",
)

ALL_TABLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")


class _Rollback(Exception):
    pass


@pytest.fixture(scope="module")
def security_db():
    """Ensure schema and runtime role exist without wiping or resetting any data."""
    if get_settings().admin_database_url:
        try:
            init_schema()
            ensure_runtime_role()
        except psycopg.OperationalError:
            pytest.skip("Postgres not reachable")
    if not ping():
        pytest.skip("Postgres not reachable")
    yield


def test_admin_pool_requires_explicit_admin_url(monkeypatch):
    monkeypatch.setattr(db_module, "_admin_pool", None)
    fake = replace(get_settings(), admin_database_url="")
    monkeypatch.setattr(db_module, "get_settings", lambda: fake)
    with pytest.raises(RuntimeError, match="ADMIN_DATABASE_URL is not configured"):
        db_module.admin_pool()


def test_ensure_runtime_role_rejects_invalid_role_name():
    conn = MagicMock()
    with pytest.raises(ValueError, match="Invalid APP_DB_USER"):
        apply_runtime_role(conn, role_name="bad-role; DROP TABLE orders", password="pw")


def test_ensure_runtime_role_rejects_same_role_as_admin():
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = {"u": "orderpilot", "d": "orderpilot"}
    with pytest.raises(RuntimeError, match="must be separate from the admin database role"):
        apply_runtime_role(conn, role_name="orderpilot", password="pw")


def test_ensure_runtime_role_requires_password_when_creating():
    conn = MagicMock()
    conn.execute.return_value.fetchone.side_effect = [
        {"u": "orderpilot"},
        {"d": "orderpilot"},
        None,
    ]
    with pytest.raises(RuntimeError, match="APP_DB_PASSWORD is required"):
        apply_runtime_role(conn, role_name="orderpilot_app", password="")


def test_ensure_runtime_role_rejects_owner_same_as_runtime():
    conn = MagicMock()
    conn.execute.return_value.fetchone.side_effect = [
        {"u": "orderpilot"},
        {"d": "orderpilot"},
    ]
    with pytest.raises(RuntimeError, match="must be separate from the object owner role"):
        apply_runtime_role(conn, role_name="orderpilot_app", password="pw", owner_role="orderpilot_app")


def test_ensure_runtime_role_rejects_missing_owner_role():
    conn = MagicMock()
    conn.execute.return_value.fetchone.side_effect = [
        {"u": "orderpilot"},
        {"d": "orderpilot"},
        None,
    ]
    with pytest.raises(RuntimeError, match="Object owner role 'ghost_owner' does not exist"):
        apply_runtime_role(conn, role_name="orderpilot_app", password="pw", owner_role="ghost_owner")


def test_ensure_runtime_role_rejects_unexpected_membership(security_db):
    if not get_settings().admin_database_url:
        pytest.skip("ADMIN_DATABASE_URL not configured")

    suffix = uuid.uuid4().hex[:8]
    runtime_role = f"tmp_rt_{suffix}"
    parent_role = f"tmp_parent_{suffix}"
    with admin_connection() as conn:
        with pytest.raises(_Rollback):
            with conn.transaction():
                conn.execute(
                    sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(parent_role))
                )
                conn.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'tmp-pw-only'").format(
                        sql.Identifier(runtime_role)
                    )
                )
                conn.execute(
                    sql.SQL("GRANT {} TO {} WITH INHERIT FALSE, SET TRUE").format(
                        sql.Identifier(parent_role), sql.Identifier(runtime_role)
                    )
                )
                with pytest.raises(RuntimeError, match=f"unexpected role memberships \\({parent_role}\\)"):
                    apply_runtime_role(conn, role_name=runtime_role, password="")
                raise _Rollback()


def test_ensure_runtime_role_rejects_owned_table_without_transfer(security_db):
    if not get_settings().admin_database_url:
        pytest.skip("ADMIN_DATABASE_URL not configured")

    suffix = uuid.uuid4().hex[:8]
    runtime_role = f"tmp_own_{suffix}"
    table_name = f"tmp_owned_tbl_{suffix}"
    with admin_connection() as conn:
        with pytest.raises(_Rollback):
            with conn.transaction():
                conn.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'tmp-pw-only'").format(
                        sql.Identifier(runtime_role)
                    )
                )
                conn.execute(
                    sql.SQL("CREATE TABLE public.{} (id SERIAL PRIMARY KEY)").format(
                        sql.Identifier(table_name)
                    )
                )
                conn.execute(
                    sql.SQL("ALTER TABLE public.{} OWNER TO {}").format(
                        sql.Identifier(table_name), sql.Identifier(runtime_role)
                    )
                )
                with pytest.raises(RuntimeError, match=f"table:public\\.{table_name}") as exc_info:
                    apply_runtime_role(conn, role_name=runtime_role, password="")
                assert f"sequence:public.{table_name}_id_seq" in str(exc_info.value)
                assert "will not be transferred automatically" in str(exc_info.value)

                owner = conn.execute(
                    "SELECT tableowner FROM pg_tables WHERE schemaname = 'public' AND tablename = %s",
                    (table_name,),
                ).fetchone()["tableowner"]
                assert owner == runtime_role
                raise _Rollback()


def test_ensure_runtime_role_rejects_owned_schema_function_and_type(security_db):
    if not get_settings().admin_database_url:
        pytest.skip("ADMIN_DATABASE_URL not configured")

    suffix = uuid.uuid4().hex[:8]
    runtime_role = f"tmp_obj_{suffix}"
    schema_name = f"tmp_sch_{suffix}"
    func_name = f"tmp_fn_{suffix}"
    type_name = f"tmp_typ_{suffix}"
    with admin_connection() as conn:
        with pytest.raises(_Rollback):
            with conn.transaction():
                conn.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'tmp-pw-only'").format(
                        sql.Identifier(runtime_role)
                    )
                )
                conn.execute(
                    sql.SQL("CREATE SCHEMA {} AUTHORIZATION {}").format(
                        sql.Identifier(schema_name), sql.Identifier(runtime_role)
                    )
                )
                conn.execute(
                    sql.SQL(
                        "CREATE FUNCTION public.{}() RETURNS INT LANGUAGE sql AS 'SELECT 1'"
                    ).format(sql.Identifier(func_name))
                )
                conn.execute(
                    sql.SQL("ALTER FUNCTION public.{}() OWNER TO {}").format(
                        sql.Identifier(func_name), sql.Identifier(runtime_role)
                    )
                )
                conn.execute(
                    sql.SQL("CREATE TYPE public.{} AS ENUM ('a', 'b')").format(
                        sql.Identifier(type_name)
                    )
                )
                conn.execute(
                    sql.SQL("ALTER TYPE public.{} OWNER TO {}").format(
                        sql.Identifier(type_name), sql.Identifier(runtime_role)
                    )
                )
                with pytest.raises(RuntimeError, match="must not own database objects") as exc_info:
                    apply_runtime_role(conn, role_name=runtime_role, password="")
                msg = str(exc_info.value)
                assert f"schema:{schema_name}" in msg
                assert f"function:public.{func_name}" in msg
                assert f"type:public.{type_name}" in msg
                raise _Rollback()


def test_ensure_runtime_role_locks_down_future_objects(security_db):
    if not get_settings().admin_database_url:
        pytest.skip("ADMIN_DATABASE_URL not configured")

    suffix = uuid.uuid4().hex[:8]
    table_name = f"tmp_future_{suffix}"
    func_name = f"tmp_future_fn_{suffix}"
    runtime_role = get_settings().app_db_user
    with admin_connection() as conn:
        with pytest.raises(_Rollback):
            with conn.transaction():
                apply_runtime_role(conn, role_name=runtime_role, password="")
                conn.execute(
                    sql.SQL("CREATE TABLE public.{} (id SERIAL PRIMARY KEY)").format(
                        sql.Identifier(table_name)
                    )
                )
                conn.execute(
                    sql.SQL(
                        "CREATE FUNCTION public.{}() RETURNS INT LANGUAGE sql AS 'SELECT 1'"
                    ).format(sql.Identifier(func_name))
                )
                for priv in ALL_TABLE_PRIVILEGES:
                    assert (
                        conn.execute(
                            "SELECT has_table_privilege(%s, %s, %s) AS ok",
                            (runtime_role, f"public.{table_name}", priv),
                        ).fetchone()["ok"]
                        is False
                    )
                for priv in ("USAGE", "SELECT", "UPDATE"):
                    assert (
                        conn.execute(
                            "SELECT has_sequence_privilege(%s, %s, %s) AS ok",
                            (runtime_role, f"public.{table_name}_id_seq", priv),
                        ).fetchone()["ok"]
                        is False
                    )
                assert (
                    conn.execute(
                        "SELECT has_function_privilege(%s, %s, 'EXECUTE') AS ok",
                        (runtime_role, f"public.{func_name}()"),
                    ).fetchone()["ok"]
                    is False
                )
                # PUBLIC must not receive implicit EXECUTE on future admin functions either.
                assert (
                    conn.execute(
                        "SELECT has_function_privilege('public', %s, 'EXECUTE') AS ok",
                        (f"public.{func_name}()",),
                    ).fetchone()["ok"]
                    is False
                )
                raise _Rollback()


def test_ensure_runtime_role_clears_global_default_privileges(security_db):
    if not get_settings().admin_database_url:
        pytest.skip("ADMIN_DATABASE_URL not configured")

    suffix = uuid.uuid4().hex[:8]
    runtime_role = f"tmp_def_{suffix}"
    table_name = f"tmp_def_tbl_{suffix}"
    with admin_connection() as conn:
        with pytest.raises(_Rollback):
            with conn.transaction():
                admin_user = conn.execute("SELECT current_user AS u").fetchone()["u"]
                conn.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'tmp-pw-only'").format(
                        sql.Identifier(runtime_role)
                    )
                )
                conn.execute(
                    sql.SQL("ALTER DEFAULT PRIVILEGES FOR ROLE {} GRANT SELECT ON TABLES TO {}").format(
                        sql.Identifier(admin_user), sql.Identifier(runtime_role)
                    )
                )
                apply_runtime_role(conn, role_name=runtime_role, password="")
                conn.execute(
                    sql.SQL("CREATE TABLE public.{} (id INT)").format(sql.Identifier(table_name))
                )
                assert (
                    conn.execute(
                        "SELECT has_table_privilege(%s, %s, 'SELECT') AS ok",
                        (runtime_role, f"public.{table_name}"),
                    ).fetchone()["ok"]
                    is False
                )
                raise _Rollback()


def test_ensure_runtime_role_rejects_unexpected_default_privileges_from_other_creator(security_db):
    if not get_settings().admin_database_url:
        pytest.skip("ADMIN_DATABASE_URL not configured")

    suffix = uuid.uuid4().hex[:8]
    runtime_role = f"tmp_dacl_{suffix}"
    other_creator = f"tmp_creator_{suffix}"
    with admin_connection() as conn:
        with pytest.raises(_Rollback):
            with conn.transaction():
                conn.execute(
                    sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(other_creator))
                )
                conn.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'tmp-pw-only'").format(
                        sql.Identifier(runtime_role)
                    )
                )
                conn.execute(
                    sql.SQL(
                        "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
                        "GRANT SELECT ON TABLES TO {}"
                    ).format(sql.Identifier(other_creator), sql.Identifier(runtime_role))
                )
                with pytest.raises(RuntimeError, match=f"creator={other_creator}"):
                    apply_runtime_role(conn, role_name=runtime_role, password="")
                raise _Rollback()


def test_ensure_runtime_role_preserves_password_when_omitted(security_db):
    if not get_settings().admin_database_url:
        pytest.skip("ADMIN_DATABASE_URL not configured")

    suffix = uuid.uuid4().hex[:8]
    runtime_role = f"tmp_pw_{suffix}"
    with admin_connection() as conn:
        with pytest.raises(_Rollback):
            with conn.transaction():
                conn.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'initial-pass-only'").format(
                        sql.Identifier(runtime_role)
                    )
                )
                before_hash = conn.execute(
                    "SELECT rolpassword FROM pg_authid WHERE rolname = %s",
                    (runtime_role,),
                ).fetchone()["rolpassword"]
                apply_runtime_role(conn, role_name=runtime_role, password="")
                after_hash = conn.execute(
                    "SELECT rolpassword FROM pg_authid WHERE rolname = %s",
                    (runtime_role,),
                ).fetchone()["rolpassword"]
                assert before_hash is not None
                assert after_hash == before_hash
                raise _Rollback()


def test_runtime_role_attributes_and_ownership(security_db):
    with connection() as conn:
        info = conn.execute(
            """
            SELECT current_user AS role_name,
                   r.rolsuper, r.rolcreatedb, r.rolcreaterole,
                   r.rolreplication, r.rolinherit, r.rolbypassrls, r.rolcanlogin
            FROM pg_roles r
            WHERE r.rolname = current_user
            """
        ).fetchone()
        assert info["rolcanlogin"] is True
        assert info["rolsuper"] is False
        assert info["rolcreatedb"] is False
        assert info["rolcreaterole"] is False
        assert info["rolreplication"] is False
        assert info["rolinherit"] is False
        assert info["rolbypassrls"] is False

        owned_tables = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tableowner = current_user"
        ).fetchall()
        owned_sequences = conn.execute(
            "SELECT sequencename FROM pg_sequences WHERE schemaname = 'public' AND sequenceowner = current_user"
        ).fetchall()
        owned_functions = conn.execute(
            """
            SELECT p.proname
            FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public' AND pg_get_userbyid(p.proowner) = current_user
            """
        ).fetchall()
        owned_schemas = conn.execute(
            """
            SELECT nspname
            FROM pg_namespace
            WHERE nspowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
              AND nspname NOT LIKE 'pg\\_%' ESCAPE '\\'
              AND nspname <> 'information_schema'
            """
        ).fetchall()
        memberships = conn.execute(
            """
            SELECT parent.rolname
            FROM pg_auth_members m
            JOIN pg_roles member ON member.oid = m.member
            JOIN pg_roles parent ON parent.oid = m.roleid
            WHERE member.rolname = current_user
            """
        ).fetchall()
        assert owned_tables == []
        assert owned_sequences == []
        assert owned_functions == []
        assert owned_schemas == []
        assert memberships == []

        can_create_schema = conn.execute(
            "SELECT has_schema_privilege(current_user, 'public', 'CREATE') AS ok"
        ).fetchone()["ok"]
        assert can_create_schema is False

        can_use_schema = conn.execute(
            "SELECT has_schema_privilege(current_user, 'public', 'USAGE') AS ok"
        ).fetchone()["ok"]
        assert can_use_schema is True

    if get_settings().admin_database_url:
        with admin_connection() as admin_conn:
            admin_user = admin_conn.execute("SELECT current_user AS u").fetchone()["u"]
        assert info["role_name"] != admin_user


def test_runtime_table_and_sequence_privileges_exact(security_db):
    with connection() as conn:
        for table in ALL_TABLES:
            expected = set(RUNTIME_TABLE_GRANTS.get(table, ()))
            for priv in ALL_TABLE_PRIVILEGES:
                has_priv = conn.execute(
                    "SELECT has_table_privilege(current_user, %s, %s) AS ok",
                    (f"public.{table}", priv),
                ).fetchone()["ok"]
                assert has_priv is (priv in expected), f"{table}: expected {priv} -> {priv in expected}"

        for seq, expected_tuple in RUNTIME_SEQUENCE_GRANTS.items():
            expected = set(expected_tuple)
            for priv in ("USAGE", "SELECT", "UPDATE"):
                has_priv = conn.execute(
                    "SELECT has_sequence_privilege(current_user, %s, %s) AS ok",
                    (f"public.{seq}", priv),
                ).fetchone()["ok"]
                assert has_priv is (priv in expected), f"{seq}: expected {priv} -> {priv in expected}"


def test_runtime_cannot_read_policies_or_write_readonly_tables(security_db):
    with connection() as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT 1 FROM policies LIMIT 1")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "INSERT INTO customers (customer_id, display_name, email, created_at) "
                "VALUES ('CUS-TEST', 'Test', 'test@example.test', now())"
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM orders WHERE order_id = 'NONEXISTENT'")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE public.should_fail (id INT)")


def test_runtime_audit_events_is_append_only(security_db):
    corr_id = f"db-sec-{uuid.uuid4().hex}"
    write_audit_event(
        correlation_id=corr_id,
        actor="system",
        action="db_security_check",
        outcome="ok",
        details={"source": "test_db_security"},
    )

    with connection() as conn:
        row = conn.execute(
            "SELECT event_id, correlation_id, actor, action, outcome FROM audit_events WHERE correlation_id = %s",
            (corr_id,),
        ).fetchone()
        assert row is not None
        assert row["action"] == "db_security_check"
        event_id = row["event_id"]

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE audit_events SET outcome = 'tampered' WHERE event_id = %s", (event_id,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM audit_events WHERE event_id = %s", (event_id,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("TRUNCATE TABLE audit_events")

        after = conn.execute(
            "SELECT outcome FROM audit_events WHERE event_id = %s", (event_id,)
        ).fetchone()
        assert after["outcome"] == "ok"


def test_admin_trigger_blocks_audit_event_mutation_and_truncate(security_db):
    if not get_settings().admin_database_url:
        pytest.skip("ADMIN_DATABASE_URL not configured")

    corr_id = f"db-sec-admin-{uuid.uuid4().hex}"
    with admin_connection() as conn:
        with pytest.raises(_Rollback):
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO audit_events (correlation_id, actor, action, outcome) "
                    "VALUES (%s, 'system', 'trigger_probe', 'ok') RETURNING event_id",
                    (corr_id,),
                ).fetchone()
                event_id = row["event_id"]

                for stmt in (
                    sql.SQL("UPDATE audit_events SET outcome = 'tampered' WHERE event_id = {}").format(
                        sql.Literal(event_id)
                    ),
                    sql.SQL("DELETE FROM audit_events WHERE event_id = {}").format(sql.Literal(event_id)),
                    sql.SQL("TRUNCATE TABLE audit_events"),
                ):
                    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="append-only"):
                        with conn.transaction():
                            conn.execute(stmt)
                raise _Rollback()
