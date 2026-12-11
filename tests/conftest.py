"""Shared test setup. pytest loads this file automatically.

The tests use a separate database (TEST_POSTGRES_DB, default recipes_test), so your real
data is never touched. The tables are built once per test run, then emptied before every
test: emptying them is much faster than dropping and creating them each time.
"""
import os
from types import SimpleNamespace

import pytest

from scraper import models
from scraper.db import connect, create_tables

TEST_DB = os.environ.get("TEST_POSTGRES_DB", "recipes_test")
# Every table, ones that point at others first.
TABLES = ["kg_evidence", "kg_alias", "kg_edge", "kg_node", "extraction_cache",
          "extraction_rejects", "model_calls", "embedding_cache", "chunks", "doc_links",
          "doc_tables", "document_versions", "fetches", "jobs", "scrapes", "pages",
          "domain_slots", "users", "workers"]


@pytest.fixture(scope="session")
def tables():
    """Build the tables from scratch, once per test run, so schema changes always apply."""
    # Safety: the tables are dropped below, so refuse anything not named *_test.
    assert TEST_DB.endswith("_test"), f"refusing to wipe database {TEST_DB!r}"
    with connect(TEST_DB) as c:
        # CASCADE: the current_versions view depends on document_versions.
        c.execute(f"DROP TABLE IF EXISTS {', '.join(TABLES)} CASCADE")
        create_tables(c)


@pytest.fixture
def conn(tables):
    """A connection to an empty test database. One per test."""
    with connect(TEST_DB) as c:
        # Empty every table (tables that point at others first) and restart the ids at 1,
        # as if freshly created.
        for table in TABLES:
            c.execute(f"DELETE FROM {table}")
        for (seq,) in c.execute(
                "SELECT sequencename FROM pg_sequences WHERE schemaname = 'public'").fetchall():
            c.execute(f"ALTER SEQUENCE {seq} RESTART")
        yield c


@pytest.fixture
def conn2(conn):
    """A second connection to the same test database: a second 'worker'."""
    with connect(TEST_DB) as c:
        # If a claim ever waits for a lock (SKIP LOCKED broken), fail fast instead of hanging.
        c.execute("SET lock_timeout = '2s'")
        yield c


@pytest.fixture
def voyage(conn, monkeypatch):
    """A fake Voyage: records each request's texts, answers with 1,024-number vectors."""
    monkeypatch.delenv("VOYAGE_MODEL", raising=False)
    sent = []

    def fake_post(body):
        sent.append(body["input"])
        data = [{"index": i, "embedding": [0.5] * 1024} for i in range(len(body["input"]))]
        return SimpleNamespace(status_code=200, headers={}, text="",
                               json=lambda: {"data": data, "usage": {"total_tokens": 10}})

    monkeypatch.setattr(models, "voyage_post", fake_post)
    for host in ("local", "voyage:bulk", "voyage:interactive"):
        conn.execute("INSERT INTO domain_slots (host, interval_s) VALUES (%s, 0)", (host,))
    return sent
