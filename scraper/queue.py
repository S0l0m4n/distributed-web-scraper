"""The job queue: claiming, finishing and retrying jobs, and queueing the links a page contains.

All coordination between workers happens here, through Postgres: who does which job,
and how often each host may be asked for a page (the domain_slots table).
"""
from urllib.parse import urlsplit

from psycopg.rows import namedtuple_row
from psycopg.types.json import Jsonb

# Seconds a job may run before another worker may take it over (its worker is presumed
# dead). A page fetch has a 10 s timeout; a model call can take a minute.
LEASES = {"fetch": 30}
MODEL_LEASE = 120  # every kind not in LEASES
MAX_ATTEMPTS = 5  # after this many claims a job that still fails is dead (the dead-letter queue)

# A job is claimable if it is queued and its retry time (if any) has come, or if it
# is running but its lease has expired (its worker died).
CLAIMABLE = """(
    (j.status = 'queued' AND (j.run_after IS NULL OR j.run_after <= now()))
    OR (j.status = 'running' AND j.lease_until < now())
)"""

# Before claiming: a job whose worker was lost on its last attempt is dead, not
# taken over for one attempt too many. SKIP LOCKED: rows another worker is busy
# with are left for later; nobody waits.
REAP = """
UPDATE jobs
SET status = 'dead', finished_at = now(), lease_until = NULL,
    last_error = 'worker lost (lease expired), no attempts left'
WHERE id IN (
    SELECT id FROM jobs
    WHERE status = 'running' AND lease_until < now() AND attempts >= %s
    FOR UPDATE SKIP LOCKED
)
"""

# Claiming takes three statements in one transaction, like time slots on a shared bus
# with the database as the arbiter:
#   1. PICK the claimable job with the highest priority, oldest first, whose host is
#      free now (next_slot_at has passed).
#      FOR UPDATE OF j, s locks both the job row and its host's row; SKIP LOCKED
#      passes over rows another worker holds. So two workers claiming at the same
#      moment never get the same job, and never book the same host twice: the second
#      one skips that host and takes a job from another host, or nothing. Nobody waits.
#   2. BOOK the host's next slot: no worker may claim a job on it until then.
#   3. TAKE the job: mark it as ours.
PICK = f"""
SELECT j.id, j.host, j.kind
FROM jobs j JOIN domain_slots s ON s.host = j.host
WHERE {CLAIMABLE} AND s.next_slot_at <= now()
ORDER BY j.priority DESC, j.id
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
RETURNING id, kind, payload, url, attempts, scrape_id, site, host, depth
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
    last_error = COALESCE(%(error)s, last_error),  -- keep an earlier note, e.g. 'worker lost'
    result = COALESCE(%(result)s, result)
WHERE id = %(id)s AND worker_id = %(worker)s AND status = 'running';
"""

# Put our job back in the queue, not claimable for `delay` seconds; or, if that was
# its last attempt, mark it dead. Like FINISH, only while we still own it.
RETRY = """
UPDATE jobs
SET status      = CASE WHEN attempts >= %(max)s THEN 'dead' ELSE 'queued' END,
    run_after   = CASE WHEN attempts >= %(max)s THEN NULL
                       ELSE now() + make_interval(secs => %(delay)s) END,
    finished_at = CASE WHEN attempts >= %(max)s THEN now() END,
    lease_until = NULL,
    last_error  = %(error)s
WHERE id = %(id)s AND worker_id = %(worker)s AND status = 'running'
RETURNING status
"""

# The site asked us to slow down (429 or 503): no worker may contact the host
# before the retry time. greatest(): never bring an existing later slot forward.
PAUSE_HOST = """
UPDATE domain_slots
SET next_slot_at = greatest(next_slot_at, now() + make_interval(secs => %s))
WHERE host = %s
"""


class LostJob(Exception):
    """Our lease expired and another worker now owns the job."""


def claim(conn, worker_id):
    """Claim the next job and book its host's next slot, or return None if nothing
    is claimable right now (no jobs, or every host with jobs is busy).

    The job comes back as a named tuple: job.id, job.kind, job.payload, job.url,
    job.attempts, job.scrape_id, job.site, job.host, job.depth. A model job's url,
    scrape_id, site and depth are None.
    """
    with conn.transaction():  # all of it, or none
        conn.execute(REAP, (MAX_ATTEMPTS,))
        picked = conn.execute(PICK).fetchone()
        if picked is None:
            return None
        job_id, host, kind = picked
        conn.execute(BOOK, (host,))
        lease = LEASES.get(kind, MODEL_LEASE)
        cur = conn.cursor(row_factory=namedtuple_row)
        return cur.execute(
            TAKE, {"worker": worker_id, "lease": lease, "id": job_id}
        ).fetchone()


def enqueue(conn, kind, host, payload=None, priority=0):
    """Queue a model job (not a page fetch: those belong to a scrape, see queue_links).
    Returns its id.

    host: the pseudo-host whose rate limit it shares, e.g. "voyage:bulk"; it needs a
    domain_slots row or the job is never claimed (create_tables adds the model hosts').
    payload: what to work on, stored as JSON. priority: higher is claimed first.
    """
    return conn.execute(
        "INSERT INTO jobs (kind, host, payload, priority) VALUES (%s, %s, %s, %s) RETURNING id",
        (kind, host, None if payload is None else Jsonb(payload), priority),
    ).fetchone()[0]


def seconds_until_free(conn):
    """How long until a host with claimable jobs is free again, or None if there's no work.

    May be 0 or less: a host is free but its jobs were locked by other workers.
    """
    return conn.execute(UNTIL_FREE).fetchone()[0]


def finish(conn, job_id, worker_id, status, error=None, result=None):
    """Mark our job as finished. Raises LostJob if we no longer own it.

    result: a model job's output (JSON-ready), for the API waiting on it."""
    cur = conn.execute(
        FINISH, {"status": status, "error": error, "id": job_id, "worker": worker_id,
                 "result": None if result is None else Jsonb(result)}
    )
    if cur.rowcount == 0:
        raise LostJob()


def retry(conn, job, worker_id, error, delay, pause_host=False):
    """Our job hit a temporary failure: try it again in `delay` seconds.

    Returns the job's new status: 'queued', or 'dead' if that was attempt MAX_ATTEMPTS.
    pause_host: the site asked us to slow down, so hold every job on job.host
    back for `delay` seconds too. Raises LostJob if we no longer own the job.
    """
    with conn.transaction():
        row = conn.execute(RETRY, {"max": MAX_ATTEMPTS, "delay": delay, "error": error,
                                   "id": job.id, "worker": worker_id}).fetchone()
        if row is None:
            raise LostJob()
        if pause_host:
            conn.execute(PAUSE_HOST, (delay, job.host))
    return row[0]


# An admin retries a job from the dead-letter queue: queued again, as if new.
REQUEUE_DEAD = """
UPDATE jobs
SET status = 'queued', attempts = 0, run_after = NULL, worker_id = NULL,
    claimed_at = NULL, finished_at = NULL, lease_until = NULL
WHERE id = %s AND status = 'dead'
RETURNING id;
"""


def requeue_dead(conn, job_id):
    """Put a dead job back in the queue with its attempts reset. Its last error is kept
    until the next attempt. Returns False if there's no dead job with this id."""
    return conn.execute(REQUEUE_DEAD, (job_id,)).fetchone() is not None


def queue_links(conn, job, links):
    """Queue the links found on `job`'s page as new jobs of the same scrape. Returns how many.

    links: (url, kind) pairs, kind "pagination" or "content" (see scraper/links.py).
    Call inside the transaction that saves the page and finishes the job.

    Limits: a pagination link keeps the parent's depth, a content link adds 1, and
    nothing deeper than max_depth is queued; nothing at all once the scrape has
    max_pages jobs. A URL already in the scrape is skipped by the database.
    An incremental scrape queues nothing. A seeded scrape follows no pagination links:
    its seeds aren't list pages, so with max_depth 0 it queues nothing.
    """
    # Lock this scrape's row until our transaction ends: a second worker queueing
    # links for the same scrape waits here, so the count below can't go stale.
    # NO KEY UPDATE, not UPDATE: our own and other workers' saved fetches and jobs point at
    # this row (foreign keys), which holds a "key share" lock on it until commit. FOR UPDATE
    # would wait for those, and two workers each holding one would deadlock.
    max_pages, max_depth, scrape_kind = conn.execute(
        "SELECT max_pages, max_depth, kind FROM scrapes WHERE id = %s FOR NO KEY UPDATE",
        (job.scrape_id,),
    ).fetchone()
    if scrape_kind == "incremental":
        return 0  # re-checks known pages only; new pages are found by full scrapes
    count = conn.execute(
        "SELECT count(*) FROM jobs WHERE scrape_id = %s", (job.scrape_id,)
    ).fetchone()[0]

    added = 0
    for url, kind in links:
        if count >= max_pages:
            break
        if kind == "pagination" and scrape_kind == "seeded":
            continue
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


def queue_redirect(conn, job, url):
    """Queue `url`, the real page that `job`'s URL turned out to be another name for, at
    the job's depth in the same scrape. Returns 1 if queued, 0 if already in the scrape.

    Unlike queue_links, in every kind of scrape and past max_pages: it stands in for the
    alias job, which made no document. It can't loop: the real page names itself, and the
    seen set queues a URL once per scrape. Call inside the transaction that finishes the job.
    """
    return conn.execute(
        "INSERT INTO jobs (scrape_id, site, host, url, depth) VALUES (%s, %s, %s, %s, %s)"
        " ON CONFLICT (scrape_id, url) DO NOTHING",
        (job.scrape_id, job.site, urlsplit(url).netloc, url, job.depth),
    ).rowcount
