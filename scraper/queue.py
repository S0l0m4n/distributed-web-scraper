"""The job queue: claiming and finishing jobs, and queueing the links a page contains.

All coordination between workers happens here, through Postgres: who does which job,
and how often each host may be asked for a page (the domain_slots table).
"""
from urllib.parse import urlsplit

from psycopg.rows import namedtuple_row

LEASE_SECONDS = 30  # a job not finished by then may be taken over by another worker

# A job is claimable if it is queued, or if it is running but its lease has expired
# (its worker died).
CLAIMABLE = "(j.status = 'queued' OR (j.status = 'running' AND j.lease_until < now()))"

# Claiming takes three statements in one transaction, like time slots on a shared bus
# with the database as the arbiter:
#   1. PICK the oldest claimable job whose host is free now (next_slot_at has passed).
#      FOR UPDATE OF j, s locks both the job row and its host's row; SKIP LOCKED
#      passes over rows another worker holds. So two workers claiming at the same
#      moment never get the same job, and never book the same host twice: the second
#      one skips that host and takes a job from another host, or nothing. Nobody waits.
#   2. BOOK the host's next slot: no worker may claim a job on it until then.
#   3. TAKE the job: mark it as ours.
PICK = f"""
SELECT j.id, j.host
FROM jobs j JOIN domain_slots s ON s.host = j.host
WHERE {CLAIMABLE} AND s.next_slot_at <= now()
ORDER BY j.id
LIMIT 1
FOR UPDATE OF j, s SKIP LOCKED
"""

BOOK = """
UPDATE domain_slots SET next_slot_at = now() + make_interval(secs => interval_s)
WHERE host = %s
"""

# Note: on the right-hand side of SET, `status` is the row's old value.
TAKE = """
UPDATE jobs
SET status      = 'running',
    worker_id   = %(worker)s,
    claimed_at  = now(),
    lease_until = now() + make_interval(secs => %(lease)s),
    attempts    = attempts + 1,
    last_error  = CASE WHEN status = 'running'
                       THEN 'worker lost (lease expired)'
                       ELSE last_error END
WHERE id = %(id)s
RETURNING id, url, attempts, scrape_id, site, depth
"""

# Seconds until the soonest host that has claimable jobs is free again (may be <= 0),
# or NULL if no host has claimable jobs.
UNTIL_FREE = f"""
SELECT EXTRACT(EPOCH FROM min(s.next_slot_at) - now())::float
FROM domain_slots s
WHERE EXISTS (SELECT 1 FROM jobs j WHERE j.host = s.host AND {CLAIMABLE})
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
    """Claim the next job and book its host's next slot, or return None if nothing
    is claimable right now (no jobs, or every host with jobs is busy).

    The job comes back as a named tuple: job.id, job.url, job.attempts,
    job.scrape_id, job.site, job.depth.
    """
    with conn.transaction():  # all three steps, or none
        picked = conn.execute(PICK).fetchone()
        if picked is None:
            return None
        job_id, host = picked
        conn.execute(BOOK, (host,))
        cur = conn.cursor(row_factory=namedtuple_row)
        return cur.execute(
            TAKE, {"worker": worker_id, "lease": lease_seconds, "id": job_id}
        ).fetchone()


def seconds_until_free(conn):
    """How long until a host with claimable jobs is free again, or None if there's no work.

    May be 0 or less: a host is free but its jobs were locked by other workers.
    """
    return conn.execute(UNTIL_FREE).fetchone()[0]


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
