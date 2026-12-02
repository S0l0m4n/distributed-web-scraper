"""The job queue: claiming and finishing jobs, and queueing the links a page contains.

All coordination between workers happens here, through Postgres.
"""
from urllib.parse import urlsplit

from psycopg.rows import namedtuple_row

LEASE_SECONDS = 30  # a job not finished by then may be taken over by another worker

# Claim one job and mark it as ours, in one statement.
# A job is claimable if it is queued, or if it is running but its lease has
# expired (its worker died). FOR UPDATE SKIP LOCKED: two workers running this
# at the same moment always get different jobs, and neither waits.
# Note: on the right-hand side of SET, `status` is the row's old value.
CLAIM = """
UPDATE jobs
SET status      = 'running',
    worker_id   = %(worker)s,
    claimed_at  = now(),
    lease_until = now() + make_interval(secs => %(lease)s),
    attempts    = attempts + 1,
    last_error  = CASE WHEN status = 'running'
                       THEN 'worker lost (lease expired)'
                       ELSE last_error END
WHERE id = (
    SELECT id FROM jobs
    WHERE status = 'queued'
       OR (status = 'running' AND lease_until < now())
    ORDER BY id
    LIMIT 1
    FOR UPDATE SKIP LOCKED
)
RETURNING id, url, attempts, scrape_id, site, depth;
"""

# Finish a job, but only if we still own it. If our lease expired and another
# worker took the job, this matches no row and we must not overwrite its result.
FINISH = """
UPDATE jobs
SET status = %(status)s, finished_at = now(), lease_until = NULL,
    last_error = COALESCE(%(error)s, last_error)  -- keep an earlier note, e.g. 'worker lost'
WHERE id = %(id)s AND worker_id = %(worker)s AND status = 'running';
"""


class LostJob(Exception):
    """Our lease expired and another worker now owns the job."""


def claim(conn, worker_id, lease_seconds=LEASE_SECONDS):
    """Claim the next job, or return None if nothing is claimable.

    The job comes back as a named tuple: job.id, job.url, job.attempts,
    job.scrape_id, job.site, job.depth.
    """
    cur = conn.cursor(row_factory=namedtuple_row)
    return cur.execute(CLAIM, {"worker": worker_id, "lease": lease_seconds}).fetchone()


def finish(conn, job_id, worker_id, status, error=None):
    """Mark our job as finished. Raises LostJob if we no longer own it."""
    cur = conn.execute(
        FINISH, {"status": status, "error": error, "id": job_id, "worker": worker_id}
    )
    if cur.rowcount == 0:
        raise LostJob()


def queue_links(conn, job, links):
    """Queue the links found on `job`'s page as new jobs of the same scrape. Returns how many.

    links: (url, kind) pairs, kind "pagination" or "content" (see scraper/links.py).
    Call inside the transaction that saves the page and finishes the job.

    Limits: a pagination link keeps the parent's depth, a content link adds 1, and
    nothing deeper than max_depth is queued; nothing at all once the scrape has
    max_pages jobs. A URL already in the scrape is skipped by the database.
    """
    # Lock this scrape's row until our transaction ends: a second worker queueing
    # links for the same scrape waits here, so the count below can't go stale.
    max_pages, max_depth = conn.execute(
        "SELECT max_pages, max_depth FROM scrapes WHERE id = %s FOR UPDATE", (job.scrape_id,)
    ).fetchone()
    count = conn.execute(
        "SELECT count(*) FROM jobs WHERE scrape_id = %s", (job.scrape_id,)
    ).fetchone()[0]

    added = 0
    for url, kind in links:
        if count >= max_pages:
            break
        depth = job.depth if kind == "pagination" else job.depth + 1
        if depth > max_depth:
            continue
        cur = conn.execute(
            "INSERT INTO jobs (scrape_id, site, host, url, depth) VALUES (%s, %s, %s, %s, %s)"
            " ON CONFLICT (scrape_id, url) DO NOTHING",
            (job.scrape_id, job.site, urlsplit(url).netloc, url, depth),
        )
        count += cur.rowcount  # 0 if the URL was already in this scrape
        added += cur.rowcount
    return added
