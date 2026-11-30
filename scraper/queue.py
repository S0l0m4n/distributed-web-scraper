"""The job queue: claiming and finishing jobs in the jobs table.

All coordination between workers happens here, through Postgres.
"""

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
RETURNING id, url, attempts;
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
    """Claim the next job. Returns (id, url, attempts), or None if nothing is claimable."""
    return conn.execute(CLAIM, {"worker": worker_id, "lease": lease_seconds}).fetchone()


def finish(conn, job_id, worker_id, status, error=None):
    """Mark our job as finished. Raises LostJob if we no longer own it."""
    cur = conn.execute(
        FINISH, {"status": status, "error": error, "id": job_id, "worker": worker_id}
    )
    if cur.rowcount == 0:
        raise LostJob()
