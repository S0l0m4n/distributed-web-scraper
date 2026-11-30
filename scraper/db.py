"""Shared database code: connection settings, table creation, saving a page."""
import os

import psycopg
from dotenv import load_dotenv

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    id          SERIAL PRIMARY KEY,
    url         TEXT NOT NULL UNIQUE,            -- one row per URL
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

-- Step 4 columns. ADD COLUMN IF NOT EXISTS upgrades an existing jobs table
-- in place, so no need to drop it.
-- lease_until: the owner must finish by then. attempts: times claimed.
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS lease_until TIMESTAMPTZ;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS attempts    INTEGER NOT NULL DEFAULT 0;
"""


def connect(dbname=None):
    """Open a connection using the settings in .env.

    dbname: use this database instead of POSTGRES_DB (the tests use this).

    autocommit=True: each statement commits on its own, unless we group
    statements with `with conn.transaction():` (all-or-nothing).
    """
    load_dotenv()
    return psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=os.environ["POSTGRES_PORT"],
        dbname=dbname or os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        autocommit=True,
    )


def create_tables(conn):
    conn.execute(SCHEMA)


# Insert the page, or if this URL is already stored, overwrite it with the new
# fetch. Saving the same page twice leaves one row, as if saved once.
SAVE_PAGE = """
INSERT INTO pages (url, status_code, fetched_at, html)
VALUES (%s, %s, %s, %s)
ON CONFLICT (url) DO UPDATE
SET status_code = EXCLUDED.status_code,
    fetched_at  = EXCLUDED.fetched_at,
    html        = EXCLUDED.html
RETURNING id;
"""


def save_page(conn, url, status_code, fetched_at, html):
    """Upsert one page. Returns its pages.id."""
    return conn.execute(SAVE_PAGE, (url, status_code, fetched_at, html)).fetchone()[0]
