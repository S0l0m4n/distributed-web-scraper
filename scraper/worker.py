"""Worker: take jobs from the jobs table one at a time, forever. Stop with Ctrl+C.

Run from the repo root: python -m scraper.worker
"""
import os
import socket
import time
from datetime import datetime, timezone

import requests

from scraper.db import connect, create_tables, save_page

# A name for this worker, e.g. "stickerbrush-12345" (computer name + process id).
WORKER_ID = f"{socket.gethostname()}-{os.getpid()}"
# Wikimedia asks bots to identify themselves with a contact.
USER_AGENT = "OnRampScraperBot/0.1 (student assignment; contact: S0l0m4n on GitHub)"
IDLE_SLEEP = 2  # seconds to wait when no job is claimable
LEASE_SECONDS = 30  # a job not finished by then may be taken over by another worker
# Test only: pause this many seconds after fetching, so a worker can be killed mid-job.
DEBUG_JOB_DELAY = float(os.environ.get("DEBUG_JOB_DELAY", "0"))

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


def finish(conn, job_id, status, error=None):
    cur = conn.execute(
        FINISH, {"status": status, "error": error, "id": job_id, "worker": WORKER_ID}
    )
    if cur.rowcount == 0:
        raise LostJob()


def main():
    print(f"[{WORKER_ID}] started")
    with connect() as conn:
        create_tables(conn)
        while True:
            job = conn.execute(CLAIM, {"worker": WORKER_ID, "lease": LEASE_SECONDS}).fetchone()
            if job is None:
                time.sleep(IDLE_SLEEP)  # nothing to do: wait, then ask again
                continue
            job_id, url, attempts = job
            print(f"[{WORKER_ID}] job {job_id} (attempt {attempts}): {url}")

            try:
                try:
                    resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=10)
                except requests.RequestException as e:
                    finish(conn, job_id, "failed", str(e))
                    print(f"[{WORKER_ID}] job {job_id}: failed: {e}")
                    continue

                if DEBUG_JOB_DELAY:
                    print(f"[{WORKER_ID}] job {job_id}: debug pause {DEBUG_JOB_DELAY:g} s")
                    time.sleep(DEBUG_JOB_DELAY)

                # Save the page and mark the job done together: both or neither.
                # If finish() raises LostJob, the page save is rolled back too.
                with conn.transaction():
                    save_page(conn, url, resp.status_code, datetime.now(timezone.utc), resp.text)
                    finish(conn, job_id, "done")
                print(f"[{WORKER_ID}] job {job_id}: {resp.status_code}, saved")
            except LostJob:
                print(f"[{WORKER_ID}] job {job_id}: lease expired and job taken over, result discarded")

            time.sleep(1)  # be polite to Wikibooks (per worker, for now)


if __name__ == "__main__":
    main()
