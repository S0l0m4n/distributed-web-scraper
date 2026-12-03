"""Tests for table creation (scraper/db.py)."""
import psycopg
import pytest

from scraper.db import SCHEMA_LOCK, create_tables


def test_creating_tables_waits_while_another_container_is_creating_them(conn, conn2):
    with conn.transaction():
        # Container 1 is in the middle of creating the tables: it holds the lock.
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK,))
        # Container 2 must wait for it. conn2 gives up after a short lock_timeout.
        conn2.execute("SET lock_timeout = '200ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            create_tables(conn2)
    create_tables(conn2)  # container 1 is done: now it goes through
