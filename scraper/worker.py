"""Worker: take jobs from the jobs table one at a time, forever. Stop with Ctrl+C.

Run from the repo root: python -m scraper.worker
"""
import os
import socket
import time
from datetime import datetime, timezone

import requests

from scraper.db import connect, create_tables, save_page
from scraper.queue import LostJob, claim, finish

# A name for this worker, e.g. "stickerbrush-12345" (computer name + process id).
WORKER_ID = f"{socket.gethostname()}-{os.getpid()}"
# Sites ask bots to identify themselves with a contact address (the brief requires it).
USER_AGENT = "OnRampScraperBot/0.1 (+https://github.com/S0l0m4n/distributed-web-scraper)"
IDLE_SLEEP = 2  # seconds to wait when no job is claimable
# Test only: pause this many seconds after fetching, so a worker can be killed mid-job.
DEBUG_JOB_DELAY = float(os.environ.get("DEBUG_JOB_DELAY", "0"))


def main():
    print(f"[{WORKER_ID}] started")
    with connect() as conn:
        create_tables(conn)
        while True:
            job = claim(conn, WORKER_ID)
            if job is None:
                time.sleep(IDLE_SLEEP)  # nothing to do: wait, then ask again
                continue
            job_id, url, attempts = job
            print(f"[{WORKER_ID}] job {job_id} (attempt {attempts}): {url}")

            try:
                try:
                    resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=10)
                except requests.RequestException as e:
                    finish(conn, job_id, WORKER_ID, "failed", str(e))
                    print(f"[{WORKER_ID}] job {job_id}: failed: {e}")
                    continue

                if DEBUG_JOB_DELAY:
                    print(f"[{WORKER_ID}] job {job_id}: debug pause {DEBUG_JOB_DELAY:g} s")
                    time.sleep(DEBUG_JOB_DELAY)

                # Save the page and mark the job done together: both or neither.
                # If finish() raises LostJob, the page save is rolled back too.
                with conn.transaction():
                    save_page(conn, url, resp.status_code, datetime.now(timezone.utc), resp.text)
                    finish(conn, job_id, WORKER_ID, "done")
                print(f"[{WORKER_ID}] job {job_id}: {resp.status_code}, saved")
            except LostJob:
                print(f"[{WORKER_ID}] job {job_id}: lease expired and job taken over, "
                      "result discarded")

            time.sleep(1)  # be polite to Wikibooks (per worker, for now)


if __name__ == "__main__":
    main()
