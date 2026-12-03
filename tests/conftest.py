"""Shared test setup. pytest loads this file automatically.

The tests use a separate database (TEST_POSTGRES_DB, default recipes_test) and
wipe its tables before every test, so your real data is never touched.
"""
import os

import pytest

from scraper.db import connect, create_tables

TEST_DB = os.environ.get("TEST_POSTGRES_DB", "recipes_test")


@pytest.fixture
def conn():
    """A connection to an empty test database. One per test."""
    # Safety: the tables are dropped below, so refuse anything not named *_test.
    assert TEST_DB.endswith("_test"), f"refusing to wipe database {TEST_DB!r}"
    with connect(TEST_DB) as c:
        # CASCADE: the current_versions view depends on document_versions.
        c.execute("DROP TABLE IF EXISTS doc_links, doc_tables, document_versions, fetches,"
                  " jobs, scrapes, pages, domain_slots, users, workers CASCADE")
        create_tables(c)
        yield c


@pytest.fixture
def conn2(conn):
    """A second connection to the same test database: a second 'worker'."""
    with connect(TEST_DB) as c:
        # If a claim ever waits for a lock (SKIP LOCKED broken), fail fast instead of hanging.
        c.execute("SET lock_timeout = '2s'")
        yield c
