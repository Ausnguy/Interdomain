from pathlib import Path
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from interdomain.storage.migrate import run_migrations
from interdomain.storage.roles import ensure_api_role
from interdomain.storage.postgres import connect


def main():
    conn = connect()

    try:
        applied = run_migrations(
            conn,
            ROOT / "sql" / "schema.sql",
            ROOT / "sql" / "migrations",
        )

        if password := os.getenv("API_DB_PASSWORD"):
            ensure_api_role(conn, password)
            print("API role is up to date.")
    finally:
        conn.close()

    if applied:
        print(f"Applied: {', '.join(applied)}")
    else:
        print("Database is up to date.")


if __name__ == "__main__":
    main()
