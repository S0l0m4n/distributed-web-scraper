"""Tests for table creation (scraper/db.py)."""
import psycopg
import pytest
from psycopg.types.json import Jsonb

from scraper.db import MODEL_HOSTS, SCHEMA_LOCK, create_tables


def test_creating_tables_waits_while_another_container_is_creating_them(conn, conn2):
    with conn.transaction():
        # Container 1 is in the middle of creating the tables: it holds the lock.
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK,))
        # Container 2 must wait for it. conn2 gives up after a short lock_timeout.
        conn2.execute("SET lock_timeout = '200ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            create_tables(conn2)
    create_tables(conn2)  # container 1 is done: now it goes through


def test_the_schema_adds_pgvector_and_the_model_hosts(conn):
    create_tables(conn)  # the conn fixture emptied domain_slots
    assert conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone()
    assert dict(conn.execute("SELECT host, interval_s FROM domain_slots").fetchall()) == MODEL_HOSTS


def test_starting_again_updates_a_model_hosts_interval_but_keeps_its_pause(conn):
    create_tables(conn)
    conn.execute("UPDATE domain_slots SET interval_s = 99, next_slot_at = now() + interval '1 hour'"
                 " WHERE host = 'anthropic:bulk'")
    create_tables(conn)  # another container starts
    interval, paused = conn.execute(
        "SELECT interval_s, next_slot_at > now() FROM domain_slots WHERE host = 'anthropic:bulk'"
    ).fetchone()
    assert (interval, paused) == (MODEL_HOSTS["anthropic:bulk"], True)


def test_a_model_job_has_no_scrape_site_url_or_depth_and_a_fetch_job_is_the_default(conn):
    model_job = conn.execute(
        "INSERT INTO jobs (kind, host, payload) VALUES ('embed', 'voyage:bulk', %s)"
        " RETURNING kind, priority, status, scrape_id, site, url, depth, payload",
        (Jsonb({"chunk_ids": [1, 2]}),),
    ).fetchone()
    assert model_job == ("embed", 0, "queued", None, None, None, None, {"chunk_ids": [1, 2]})

    scrape_id = conn.execute("INSERT INTO scrapes (site, max_pages, max_depth)"
                             " VALUES ('test', 10, 1) RETURNING id").fetchone()[0]
    fetch_kind = conn.execute(
        "INSERT INTO jobs (scrape_id, site, host, url, depth)"
        " VALUES (%s, 'test', 'h', 'http://h/', 0) RETURNING kind", (scrape_id,),
    ).fetchone()[0]
    assert fetch_kind == "fetch"
