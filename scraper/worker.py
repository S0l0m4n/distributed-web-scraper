"""Worker: take jobs from the jobs table one at a time, forever. Stop with Ctrl+C.

Run from the repo root: python -m scraper.worker
"""
import os
import socket
import time
from datetime import datetime, timezone

import requests

from scraper.config import USER_AGENT, load_sites
from scraper.db import connect, create_tables, save_page
from scraper.links import extract_links, link_kind
from scraper.queue import LostJob, claim, finish, queue_links, seconds_until_free
from scraper.robots import RobotsUnavailable, allowed

# A name for this worker, e.g. "stickerbrush-12345" (computer name + process id).
WORKER_ID = f"{socket.gethostname()}-{os.getpid()}"
IDLE_SLEEP = 2  # longest wait when no job is claimable, before asking again
MIN_SLEEP = 0.05  # shortest wait, so a worker never asks the database in a tight loop
# Test only: pause this many seconds after fetching, so a worker can be killed mid-job.
DEBUG_JOB_DELAY = float(os.environ.get("DEBUG_JOB_DELAY", "0"))


def links_to_queue(resp, site):
    """The (url, kind) pairs worth queueing from this response, or [] if none."""
    if site is None or resp.status_code != 200 or "html" not in resp.headers.get(
        "Content-Type", ""
    ):
        return []
    found = extract_links(resp.text, resp.url)  # resp.url: after redirects
    return [(u, kind) for u in found if (kind := link_kind(u, site))]


def idle_wait(conn):
    """Seconds to wait when nothing is claimable: until a busy host with work is free
    again, within MIN_SLEEP..IDLE_SLEEP. IDLE_SLEEP if there's no work at all."""
    wait = seconds_until_free(conn)
    if wait is None:
        return IDLE_SLEEP
    return min(IDLE_SLEEP, max(MIN_SLEEP, wait))


def main():
    print(f"[{WORKER_ID}] started")
    sites = load_sites()
    with connect() as conn:
        create_tables(conn)
        while True:
            job = claim(conn, WORKER_ID)
            if job is None:
                time.sleep(idle_wait(conn))  # nothing claimable now: wait, then ask again
                continue
            job_id, url = job.id, job.url
            print(f"[{WORKER_ID}] job {job_id} (attempt {job.attempts}, depth {job.depth}): {url}")

            try:
                try:
                    if not allowed(url):  # robots.txt says no: never request the page
                        finish(conn, job_id, WORKER_ID, "skipped", "blocked by robots.txt")
                        print(f"[{WORKER_ID}] job {job_id}: skipped, blocked by robots.txt")
                        continue
                    resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=10)
                except (requests.RequestException, RobotsUnavailable) as e:
                    finish(conn, job_id, WORKER_ID, "failed", str(e))
                    print(f"[{WORKER_ID}] job {job_id}: failed: {e}")
                    continue

                if DEBUG_JOB_DELAY:
                    print(f"[{WORKER_ID}] job {job_id}: debug pause {DEBUG_JOB_DELAY:g} s")
                    time.sleep(DEBUG_JOB_DELAY)

                links = links_to_queue(resp, sites.get(job.site))

                # Save the page, queue its links and mark the job done together: all or
                # nothing. If finish() raises LostJob, the save and the links roll back too.
                with conn.transaction():
                    save_page(conn, url, resp.status_code, datetime.now(timezone.utc), resp.text)
                    added = queue_links(conn, job, links)
                    finish(conn, job_id, WORKER_ID, "done")
                print(f"[{WORKER_ID}] job {job_id}: {resp.status_code}, saved, "
                      f"{added} new jobs from {len(links)} links")
            except LostJob:
                print(f"[{WORKER_ID}] job {job_id}: lease expired and job taken over, "
                      "result discarded")
            # No pause here: claim() only hands out a job whose host is free (domain_slots).


if __name__ == "__main__":
    main()
