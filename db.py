"""Shared database code: connection settings and table creation."""
import os

import psycopg
from dotenv import load_dotenv

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    id          SERIAL PRIMARY KEY,
    url         TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    fetched_at  TIMESTAMPTZ NOT NULL,
    html        TEXT NOT NULL
);

-- The to-do list shared by all workers. One row = one URL to fetch.
CREATE TABLE IF NOT EXISTS jobs (
    id          SERIAL PRIMARY KEY,
    url         TEXT NOT NULL UNIQUE,            -- same URL can't be queued twice
    status      TEXT NOT NULL DEFAULT 'queued',  -- queued / running / done / failed
    worker_id   TEXT,                            -- who took it
    claimed_at  TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    last_error  TEXT
);
"""


def connect():
    """Open a connection using the settings in .env.

    autocommit=True: each statement commits on its own, unless we group
    statements with `with conn.transaction():` (all-or-nothing).
    """
    load_dotenv()
    return psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=os.environ["POSTGRES_PORT"],
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        autocommit=True,
    )


def create_tables(conn):
    conn.execute(SCHEMA)

