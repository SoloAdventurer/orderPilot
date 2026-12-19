"""Idempotent least-privilege PostgreSQL role and grant management.

Run via the admin connection (never the runtime connection). Safe to run on both
new empty volumes and existing persistent Docker volumes.
"""

from __future__ import annotations

import re

import psycopg
from psycopg import sql

_ROLE_PATTERN = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

# Exact runtime privileges derived from the repository's SQL queries.
# `policies` is intentionally omitted: seeded for audit only, never queried at runtime.
# `audit_events` is strictly append-only: SELECT and INSERT only.
RUNTIME_TABLE_GRANTS: dict[str, tuple[str, ...]] = {
    "customers": ("SELECT",),
    "orders": ("SELECT", "UPDATE"),
    "order_items": ("SELECT",),
    "shipments": ("SELECT",),
    "support_cases": ("SELECT", "INSERT"),
    "approvals": ("SELECT", "INSERT", "UPDATE"),
    "sessions": ("SELECT", "INSERT", "UPDATE"),
    "case_memory": ("SELECT", "INSERT", "DELETE"),
    "audit_events": ("SELECT", "INSERT"),
}

RUNTIME_SEQUENCE_GRANTS: dict[str, tuple[str, ...]] = {
    "case_memory_memory_id_seq": ("USAGE", "SELECT"),
    "audit_events_event_id_seq": ("USAGE", "SELECT"),
}

_RELKIND_LABELS = {
    "r": "table",
    "p": "partitioned_table",
    "S": "sequence",
    "v": "view",
    "m": "materialized_view",
    "f": "foreign_table",
    "i": "index",
    "I": "partitioned_index",
    "c": "composite_type",
}

_DEFAULT_ACL_OBJ_TYPES = {
    "r": "TABLES",
    "S": "SEQUENCES",
    "f": "FUNCTIONS",
}


def _validate_role_name(role_name: str, *, label: str = "APP_DB_USER") -> str:
    if not _ROLE_PATTERN.fullmatch(role_name):
        raise ValueError(
            f"Invalid {label} {role_name!r}: must match {_ROLE_PATTERN.pattern}"
        )
    return role_name


def _assert_no_role_memberships(conn: psycopg.Connection, role: str) -> None:
    """Reject any pre-existing role memberships granted to the runtime role."""
    rows = conn.execute(
        """
        SELECT parent.rolname
        FROM pg_auth_members m
        JOIN pg_roles member ON member.oid = m.member
        JOIN pg_roles parent ON parent.oid = m.roleid
        WHERE member.rolname = %s
        ORDER BY parent.rolname
        """,
        (role,),
    ).fetchall()
    if rows:
        memberships = ", ".join(r["rolname"] for r in rows)
        raise RuntimeError(
            f"Runtime database role {role!r} has unexpected role memberships ({memberships}); "
            "refusing to proceed. Revoke them manually before running bootstrap."
        )


def _assert_no_owned_objects(conn: psycopg.Connection, role: str) -> None:
    """Fail if the runtime role owns any databases, schemas, relations, routines, or types.

    Never transfers ownership automatically.
    """
    owned: list[str] = []

    for r in conn.execute(
        """
        SELECT d.datname AS name
        FROM pg_database d
        JOIN pg_roles r ON r.oid = d.datdba
        WHERE r.rolname = %s
        ORDER BY d.datname
        """,
        (role,),
    ).fetchall():
        owned.append(f"database:{r['name']}")

    for r in conn.execute(
        """
        SELECT n.nspname AS name
        FROM pg_namespace n
        JOIN pg_roles r ON r.oid = n.nspowner
        WHERE r.rolname = %s
          AND n.nspname NOT LIKE 'pg\\_%%' ESCAPE '\\'
          AND n.nspname <> 'information_schema'
        ORDER BY n.nspname
        """,
        (role,),
    ).fetchall():
        owned.append(f"schema:{r['name']}")

    for r in conn.execute(
        """
        SELECT n.nspname || '.' || c.relname AS name, c.relkind
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_roles r ON r.oid = c.relowner
        WHERE r.rolname = %s
          AND n.nspname NOT LIKE 'pg\\_%%' ESCAPE '\\'
          AND n.nspname <> 'information_schema'
        ORDER BY n.nspname, c.relname
        """,
        (role,),
    ).fetchall():
        kind = _RELKIND_LABELS.get(r["relkind"], f"relkind({r['relkind']})")
        owned.append(f"{kind}:{r['name']}")

    for r in conn.execute(
        """
        SELECT n.nspname || '.' || p.proname AS name
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        JOIN pg_roles r ON r.oid = p.proowner
        WHERE r.rolname = %s
          AND n.nspname NOT LIKE 'pg\\_%%' ESCAPE '\\'
          AND n.nspname <> 'information_schema'
        ORDER BY n.nspname, p.proname
        """,
        (role,),
    ).fetchall():
        owned.append(f"function:{r['name']}")

    for r in conn.execute(
        """
        SELECT n.nspname || '.' || t.typname AS name
        FROM pg_type t
        JOIN pg_namespace n ON n.oid = t.typnamespace
        JOIN pg_roles r ON r.oid = t.typowner
        WHERE r.rolname = %s
          AND n.nspname NOT LIKE 'pg\\_%%' ESCAPE '\\'
          AND n.nspname <> 'information_schema'
          AND t.typelem = 0
          AND t.typrelid = 0
        ORDER BY n.nspname, t.typname
        """,
        (role,),
    ).fetchall():
        owned.append(f"type:{r['name']}")

    if owned:
        summary = ", ".join(owned)
        raise RuntimeError(
            f"Runtime database role {role!r} must not own database objects, but owns: {summary}. "
            "Ownership will not be transferred automatically; reassign ownership manually."
        )


def _assert_no_unexpected_default_privileges(conn: psycopg.Connection, role: str) -> None:
    """Reject any remaining default ACL granting future privileges to PUBLIC or the runtime role."""
    rows = conn.execute(
        """
        SELECT pg_get_userbyid(d.defaclrole) AS creator,
               COALESCE(n.nspname, '<global>') AS schema_name,
               d.defaclobjtype AS obj_type,
               CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END AS grantee_name,
               a.privilege_type
        FROM pg_default_acl d
        LEFT JOIN pg_namespace n ON n.oid = d.defaclnamespace
        CROSS JOIN LATERAL aclexplode(d.defaclacl) AS a
        WHERE (n.nspname IS NULL OR n.nspname = 'public')
          AND d.defaclobjtype IN ('r', 'S', 'f')
          AND (a.grantee = 0 OR a.grantee = (SELECT oid FROM pg_roles WHERE rolname = %s))
        ORDER BY creator, schema_name, obj_type, grantee_name, privilege_type
        """,
        (role,),
    ).fetchall()
    if rows:
        details = ", ".join(
            f"creator={r['creator']} scope={r['schema_name']} "
            f"type={_DEFAULT_ACL_OBJ_TYPES.get(r['obj_type'], r['obj_type'])} "
            f"grantee={r['grantee_name']} priv={r['privilege_type']}"
            for r in rows
        )
        raise RuntimeError(
            f"Unexpected default privileges remain for future objects in public/global scope: {details}."
        )


def ensure_runtime_role(
    conn: psycopg.Connection,
    *,
    role_name: str,
    password: str = "",
    owner_role: str | None = None,
) -> None:
    """Create/update the restricted runtime role and synchronize exact grants.

    - Rejects any pre-existing role memberships on the runtime role.
    - Rejects any database objects owned by the runtime role (never transfers ownership).
    - Explicitly locks down global and `public`-schema default privileges `FOR ROLE <owner>`
      (defaulting to `current_user`) and verifies no unexpected default grants remain.
    - Preserves an existing role's password when `password` is empty.
    """
    role = _validate_role_name(role_name)
    current_user = conn.execute("SELECT current_user AS u").fetchone()["u"]
    current_db = conn.execute("SELECT current_database() AS d").fetchone()["d"]
    owner = _validate_role_name(owner_role or current_user, label="owner_role")

    if role == current_user:
        raise RuntimeError(
            f"APP_DB_USER ({role!r}) must be separate from the admin database role ({current_user!r})."
        )
    if role == owner:
        raise RuntimeError(
            f"APP_DB_USER ({role!r}) must be separate from the object owner role ({owner!r})."
        )
    if owner != current_user:
        owner_exists = (
            conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (owner,)).fetchone() is not None
        )
        if not owner_exists:
            raise RuntimeError(f"Object owner role {owner!r} does not exist.")

    role_ident = sql.Identifier(role)
    owner_ident = sql.Identifier(owner)
    db_ident = sql.Identifier(current_db)
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is not None

    if exists:
        _assert_no_role_memberships(conn, role)
        _assert_no_owned_objects(conn, role)

    with conn.transaction():
        role_attrs = sql.SQL(
            "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOINHERIT NOBYPASSRLS"
        )
        if not exists:
            if not password:
                raise RuntimeError(
                    f"APP_DB_PASSWORD is required to create runtime database role {role!r}."
                )
            conn.execute(
                sql.SQL("CREATE ROLE {} WITH {} PASSWORD {}").format(
                    role_ident, role_attrs, sql.Literal(password)
                )
            )
        elif password:
            conn.execute(
                sql.SQL("ALTER ROLE {} WITH {} PASSWORD {}").format(
                    role_ident, role_attrs, sql.Literal(password)
                )
            )
        else:
            conn.execute(sql.SQL("ALTER ROLE {} WITH {}").format(role_ident, role_attrs))

        # Database and schema lockdown: runtime can connect and use `public`, never create objects.
        conn.execute(sql.SQL("REVOKE CREATE, TEMPORARY ON DATABASE {} FROM PUBLIC").format(db_ident))
        conn.execute(sql.SQL("REVOKE CREATE, TEMPORARY ON DATABASE {} FROM {}").format(db_ident, role_ident))
        conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(db_ident, role_ident))

        conn.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM PUBLIC"))
        conn.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM {}").format(role_ident))
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role_ident))

        # Clear all existing table, sequence, and function privileges before granting exact allowlist.
        conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM PUBLIC"))
        conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM {}").format(role_ident))
        conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC"))
        conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM {}").format(role_ident))
        conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC"))
        conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public FROM {}").format(role_ident))

        # Default privileges for future objects created by the intended admin/owner role stay
        # locked down in BOTH global scope (defaclnamespace = 0) and schema `public`.
        for obj_type in ("TABLES", "SEQUENCES", "FUNCTIONS"):
            obj_sql = sql.SQL(obj_type)
            conn.execute(
                sql.SQL("ALTER DEFAULT PRIVILEGES FOR ROLE {} REVOKE ALL ON {} FROM PUBLIC, {}").format(
                    owner_ident, obj_sql, role_ident
                )
            )
            conn.execute(
                sql.SQL(
                    "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public REVOKE ALL ON {} FROM PUBLIC, {}"
                ).format(owner_ident, obj_sql, role_ident)
            )

        _assert_no_unexpected_default_privileges(conn, role)

        # Grant exact table-by-table permissions.
        for table, privileges in RUNTIME_TABLE_GRANTS.items():
            priv_sql = sql.SQL(", ").join(sql.SQL(p) for p in privileges)
            conn.execute(
                sql.SQL("GRANT {} ON TABLE {} TO {}").format(
                    priv_sql, sql.Identifier("public", table), role_ident
                )
            )

        # Grant exact sequence permissions.
        for sequence, privileges in RUNTIME_SEQUENCE_GRANTS.items():
            priv_sql = sql.SQL(", ").join(sql.SQL(p) for p in privileges)
            conn.execute(
                sql.SQL("GRANT {} ON SEQUENCE {} TO {}").format(
                    priv_sql, sql.Identifier("public", sequence), role_ident
                )
            )
