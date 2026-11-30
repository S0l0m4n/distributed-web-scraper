"""Step 2: take jobs from the jobs table one at a time until none are left."""
import os
import socket
import time
from datetime import datetime, timezone

import requests

from db import connect, create_tables
from fetch_one import USER_AGENT

# A name for this worker, e.g. "stickerbrush-12345" (computer name + process id).
WORKER_ID = f"{socket.gethostname()}-{os.getpid()}"

# Take the oldest queued job and mark it as ours, in one statement.
# FOR UPDATE locks the chosen row; SKIP LOCKED makes other workers pass over
# rows that are already locked instead of waiting. So two workers running this
# at the same moment always get different jobs.
CLAIM = """
UPDATE jobs
SET status = 'running', worker_id = %s, claimed_at = now()
WHERE id = (
    SELECT id FROM jobs
    WHERE status = 'queued'
    ORDER BY id
    LIMIT 1
    FOR UPDATE SKIP LOCKED
)
RETURNING id, url;
"""


def main():
    print(f"[{WORKER_ID}] started")
    with connect() as conn:
        create_tables(conn)
        while True:
            job = conn.execute(CLAIM, (WORKER_ID,)).fetchone()
            if job is None:
                print(f"[{WORKER_ID}] no queued jobs left, stopping")
                break
            job_id, url = job
            print(f"[{WORKER_ID}] job {job_id}: {url}")

            try:
                resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=10)
            except requests.RequestException as e:
                conn.execute(
                    "UPDATE jobs SET status = 'failed', finished_at = now(), "
                    "last_error = %s WHERE id = %s",
                    (str(e), job_id),
                )
                print(f"[{WORKER_ID}] job {job_id}: failed: {e}")
                continue

            # Save the page and mark the job done together: both or neither.
            with conn.transaction():
                conn.execute(
                    "INSERT INTO pages (url, status_code, fetched_at, html) "
                    "VALUES (%s, %s, %s, %s)",
                    (url, resp.status_code, datetime.now(timezone.utc), resp.text),
                )
                conn.execute(
                    "UPDATE jobs SET status = 'done', finished_at = now() WHERE id = %s",
                    (job_id,),
                )
            print(f"[{WORKER_ID}] job {job_id}: {resp.status_code}, saved")

            time.sleep(1)  # be polite to Wikibooks (per worker, for now)


if __name__ == "__main__":
    main()
