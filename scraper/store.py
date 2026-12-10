"""Saving what a worker fetched: the raw page, and the cleaned document's versions.

The worker calls these inside the transaction that also queues the page's links and
finishes its job, so either everything is saved or nothing is.
"""
from psycopg.types.json import Jsonb

from scraper.queue import enqueue
from scraper.retries import outcome

# The page's row, created the first time we see its URL, and whether it's gone.
# gone (404/410): removed_at keeps the first time it was found gone. Otherwise the
# page works (again), so removed_at is cleared. Its versions are never touched.
SAVE_PAGE = """
INSERT INTO pages (url, site, removed_at)
VALUES (%(url)s, %(site)s, CASE WHEN %(gone)s THEN now() END)
ON CONFLICT (url) DO UPDATE
SET removed_at = CASE WHEN %(gone)s THEN COALESCE(pages.removed_at, now()) END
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
INSERT INTO document_versions
    (page_id, version, content_hash, title, doc_type, blocks, recipe, fetch_id, text)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
RETURNING id;
"""


def blocks_text(blocks):
    """The plain text of the blocks, in page order, for full-text search: headings,
    paragraphs, list items, table column names and cells. Images are left out."""
    parts = []
    for b in blocks:
        if b.type in ("heading", "paragraph"):
            parts.append(b.text)
        elif b.type == "list":
            parts.extend(b.items)
        elif b.type == "table":
            for row in ([b.header] if b.header else []) + b.rows:
                parts.extend(cell for cell in row if cell)
    return "\n".join(parts)


def save_fetch(conn, url, site, scrape_id, status_code, fetched_at, html):
    """Store what the site returned for url in this scrape. Returns (page_id, fetch_id).

    A 404 or 410 marks the page removed; any other status marks it active.
    """
    gone = outcome(status_code) == "removed"
    page_id = conn.execute(SAVE_PAGE, {"url": url, "site": site, "gone": gone}).fetchone()[0]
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

    Returns the new version number, or None if the content hasn't changed. A new version
    is queued for chunking in the same transaction, so none is ever left unchunked.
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
            page_id, version, doc.content_hash, doc.title, doc.doc_type,
            Jsonb([b.model_dump() for b in doc.blocks]),
            None if doc.recipe is None else Jsonb(doc.recipe.model_dump()),  # SQL NULL
            fetch_id, blocks_text(doc.blocks),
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
        enqueue(conn, "chunk", "local", {"version_id": version_id})
    return version
