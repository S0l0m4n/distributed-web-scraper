"""Saving what a worker fetched: the raw page, and the cleaned document's versions.

The worker calls these inside the transaction that also queues the page's links and
finishes its job, so either everything is saved or nothing is.
"""
from psycopg.types.json import Jsonb

# The page's row, created the first time we see its URL. "DO UPDATE" changes
# nothing, but unlike "DO NOTHING" it still returns the existing row's id.
SAVE_PAGE = """
INSERT INTO pages (url, site) VALUES (%s, %s)
ON CONFLICT (url) DO UPDATE SET url = EXCLUDED.url
RETURNING id;
"""

# One fetch per page per scrape: a repeat of the job overwrites it, so running a
# job twice leaves the database as if it ran once.
SAVE_FETCH = """
INSERT INTO fetches (page_id, scrape_id, status_code, fetched_at, html)
VALUES (%s, %s, %s, %s, %s)
ON CONFLICT (page_id, scrape_id) DO UPDATE
SET status_code = EXCLUDED.status_code,
    fetched_at  = EXCLUDED.fetched_at,
    html        = EXCLUDED.html,
    rejected    = NULL
RETURNING id;
"""

LATEST_VERSION = """
SELECT version, content_hash FROM document_versions
WHERE page_id = %s ORDER BY version DESC LIMIT 1;
"""

SAVE_VERSION = """
INSERT INTO document_versions (page_id, version, content_hash, title, blocks, recipe, fetch_id)
VALUES (%s, %s, %s, %s, %s, %s, %s)
RETURNING id;
"""


def save_fetch(conn, url, site, scrape_id, status_code, fetched_at, html):
    """Store what the site returned for url in this scrape. Returns (page_id, fetch_id)."""
    page_id = conn.execute(SAVE_PAGE, (url, site)).fetchone()[0]
    fetch_id = conn.execute(
        SAVE_FETCH, (page_id, scrape_id, status_code, fetched_at, html)
    ).fetchone()[0]
    return page_id, fetch_id


def reject(conn, fetch_id, reason):
    """Record why this fetch's document failed validation. No version is made."""
    conn.execute("UPDATE fetches SET rejected = %s WHERE id = %s", (reason, fetch_id))


def save_version(conn, page_id, fetch_id, doc):
    """Store doc (a scraper.schema.Document) as the page's next version, with its
    tables and links, unless its content hash equals the latest version's.

    Returns the new version number, or None if the content hasn't changed.
    """
    with conn.transaction():
        # Lock the page's row until our transaction ends: a second worker saving the
        # same page waits here, so two workers can't both make "version 3".
        conn.execute("SELECT 1 FROM pages WHERE id = %s FOR UPDATE", (page_id,))
        latest = conn.execute(LATEST_VERSION, (page_id,)).fetchone()
        if latest is not None and latest[1] == doc.content_hash:
            return None  # same content as the latest version: nothing new
        version = 1 if latest is None else latest[0] + 1

        version_id = conn.execute(SAVE_VERSION, (
            page_id, version, doc.content_hash, doc.title,
            Jsonb([b.model_dump() for b in doc.blocks]), Jsonb(doc.recipe.model_dump()),
            fetch_id,
        )).fetchone()[0]

        tables = [b for b in doc.blocks if b.type == "table"]
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO doc_tables (version_id, position, header, rows)"
                " VALUES (%s, %s, %s, %s)",
                [(version_id, i, None if t.header is None else Jsonb(t.header), Jsonb(t.rows))
                 for i, t in enumerate(tables)],
            )
            cur.executemany(
                "INSERT INTO doc_links (version_id, position, url, text) VALUES (%s, %s, %s, %s)",
                [(version_id, i, link.url, link.text) for i, link in enumerate(doc.links)],
            )
    return version
