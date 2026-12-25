"""Batch writes against a real Postgres."""

import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from interdomain.processing.rollups import PrefixActivityTracker
from interdomain.storage.migrate import run_migrations
from interdomain.storage.postgres import write_batch

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = [pytest.mark.database, pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL is not set")]
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def conn():
    name = f"interdomain_test_{secrets.token_hex(4)}"
    with psycopg.connect(URL, autocommit=True) as server:
        server.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            with psycopg.connect(make_conninfo(URL, dbname=name), autocommit=True) as found:
                run_migrations(found, ROOT / "sql/schema.sql", ROOT / "sql/migrations")
                yield found
        finally:
            server.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def rows(n=3):
    return [{"observed_at": datetime.now(timezone.utc), "peer": "192.0.2.1", "peer_asn": "1", "path": [1, 2], "collector": "rrc00", "collector_region": "global", "event_type": "announcement", "prefix": f"10.0.{i}.0/24", "next_hop": None} for i in range(n)]


def totals(conn):
    return conn.execute("SELECT (SELECT COUNT(*) FROM bgp_events), (SELECT SUM(announcements) FROM bgp_minute_stats)").fetchone()


def test_a_batch_retried_after_a_lost_reply_counts_once(conn):
    batch, tracker = rows(), PrefixActivityTracker()
    assert write_batch(conn, batch, tracker, {("t", 0): 10}) == 3
    assert write_batch(conn, batch, tracker, {("t", 0): 10}) == 0
    assert totals(conn) == (3, 3)
    assert write_batch(conn, rows(2), tracker, {("t", 0): 12}) == 2
    assert totals(conn) == (5, 5)


def test_a_recreated_topic_with_lower_offsets_still_works(conn):
    write_batch(conn, rows(), PrefixActivityTracker(), {("t", 0): 1000})
    assert write_batch(conn, rows(), PrefixActivityTracker(), {("t", 0): 5}) == 3
