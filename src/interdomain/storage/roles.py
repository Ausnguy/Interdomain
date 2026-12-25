import psycopg
from psycopg import sql

API_ROLE = "interdomain_api"

# What the public API can touch. Anything not listed, it cannot even read.
READS = ("events", "event_log", "networks", "routes", "detector_state", "bgp_minute_stats", "api_keys")


def ensure_api_role(conn: psycopg.Connection, password: str) -> None:
    """Create or update the login the public API uses. Safe to run again."""
    role = sql.Identifier(API_ROLE)

    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (API_ROLE,))
        verb = "ALTER" if cur.fetchone() else "CREATE"
        cur.execute(
            sql.SQL(
                verb + " ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS "
                "CONNECTION LIMIT 15 PASSWORD {}"
            ).format(role, sql.Literal(password))
        )
        cur.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(role))
        cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))

        for table in READS:
            cur.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(sql.Identifier(table), role))

        cur.execute(sql.SQL("GRANT INSERT ON api_keys TO {}").format(role))
        cur.execute(sql.SQL("GRANT UPDATE (last_used_on, revoked_at) ON api_keys TO {}").format(role))
