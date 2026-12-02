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

-- One scrape run of one site. Its limits are copied from sites.yaml at start,
-- so editing the file doesn't change a scrape that's already running.
CREATE TABLE IF NOT EXISTS scrapes (
    id          SERIAL PRIMARY KEY,
    site        TEXT NOT NULL,                   -- a name from sites.yaml
    max_pages   INTEGER NOT NULL,
    max_depth   INTEGER NOT NULL,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The to-do list shared by all workers. One row = one URL to fetch in one scrape.
CREATE TABLE IF NOT EXISTS jobs (
    id          SERIAL PRIMARY KEY,
    scrape_id   INTEGER NOT NULL REFERENCES scrapes (id),
    site        TEXT NOT NULL,                   -- copied from the scrape, saves a join
    host        TEXT NOT NULL,                   -- e.g. en.wikibooks.org (rate limit below)
    url         TEXT NOT NULL,                   -- normalized (scraper/urls.py)
    depth       INTEGER NOT NULL,                -- 0 = start URL
    status      TEXT NOT NULL DEFAULT 'queued',  -- queued running done skipped removed dead
    worker_id   TEXT,                            -- who took it
    claimed_at  TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    last_error  TEXT,
    lease_until TIMESTAMPTZ,                     -- the owner must finish by then
    attempts    INTEGER NOT NULL DEFAULT 0,      -- times claimed
    run_after   TIMESTAMPTZ,                     -- retry: not claimable before (NULL = now)
    UNIQUE (scrape_id, url)                      -- the "seen" set: a URL once per scrape
);
-- NOTE: Using CREATE TABLE IF NOT EXISTS leaves an existing jobs table as it was.
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS run_after TIMESTAMPTZ;

-- Rate limit shared by all workers: at most one request per interval_s to each host.
-- A job is claimable only when its host's row is here and next_slot_at has passed.
CREATE TABLE IF NOT EXISTS domain_slots (
    host         TEXT PRIMARY KEY,                  -- e.g. en.wikibooks.org
    interval_s   DOUBLE PRECISION NOT NULL,         -- seconds between requests (sites.yaml)
    next_slot_at TIMESTAMPTZ NOT NULL DEFAULT now() -- the next request may go out from then
);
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
