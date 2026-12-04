"""Scaling benchmark: scrape the test server's 612 benchmark pages with N workers, from an
empty database, and append the time to bench/results.csv. Run from the repo root, with the
stack up (docker compose up -d):

    python -m bench.run 1        (then 2, then 4; chart: open bench/chart.html)

Uses its own database, recipes_bench (created if missing, emptied before every run), and N
one-off worker containers started for the run, so your recipes data and running workers are
never touched. Leave other scrapes idle during a run: they share the laptop's cores.
"""
import argparse
import csv
import subprocess
import time
from datetime import datetime
from pathlib import Path

from scraper.config import load_sites
from scraper.db import connect, create_tables
from scraper.start import start_scrape

BENCH_DB = "recipes_bench"
RESULTS = Path(__file__).resolve().parent / "results.csv"
COLUMNS = ["workers", "jobs", "documents", "seconds", "pages_per_min", "retried", "bench_delay",
           "started_at"]


def fresh_database():
    """recipes_bench with empty tables."""
    with connect() as c:  # the usual database, only to create the bench one
        if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (BENCH_DB,)).fetchone():
            c.execute(f"CREATE DATABASE {BENCH_DB}")
    with connect(BENCH_DB) as c:
        c.execute("DROP SCHEMA public CASCADE")  # every table, gone
        c.execute("CREATE SCHEMA public")
        create_tables(c)


def start_workers(n):
    names = [f"bench-w{i}" for i in range(1, n + 1)]
    for name in names:
        subprocess.run(["docker", "compose", "run", "-d", "--rm", "--no-deps", "--name", name,
                        "-e", f"POSTGRES_DB={BENCH_DB}", "worker"],
                       check=True, capture_output=True)
    return names


def bench_delay():
    """The delay the running test server adds to each benchmark reply (BENCH_DELAY)."""
    out = subprocess.run(["docker", "compose", "exec", "testserver", "printenv", "BENCH_DELAY"],
                         capture_output=True, text=True)
    return out.stdout.strip() or "?"


def wait_until(check, what, timeout=120):
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise TimeoutError(f"gave up waiting for {what}")
        time.sleep(0.5)


def main():
    parser = argparse.ArgumentParser(description="Time the benchmark scrape with N workers.")
    parser.add_argument("workers", type=int)
    n = parser.parse_args().workers

    started_at = datetime.now().isoformat(timespec="seconds")
    fresh_database()
    names = start_workers(n)
    try:
        with connect(BENCH_DB) as c:
            # Start timing only once every worker is up (has sent its first heartbeat).
            wait_until(lambda: c.execute("SELECT count(*) FROM workers").fetchone()[0] >= n,
                       f"{n} workers to start")
            scrape_id = start_scrape(c, "bench", load_sites())
            print(f"{n} worker(s): scrape {scrape_id} started")
            unfinished = "SELECT count(*) FROM jobs WHERE status IN ('queued', 'running')"
            wait_until(lambda: c.execute(unfinished).fetchone()[0] == 0,
                       "the scrape to finish", timeout=3600)
            seconds, jobs = c.execute(
                "SELECT extract(epoch FROM max(j.finished_at) - s.started_at), count(*) "
                "FROM jobs j JOIN scrapes s ON s.id = j.scrape_id WHERE j.status = 'done' "
                "GROUP BY s.started_at").fetchone()
            documents = c.execute("SELECT count(*) FROM document_versions").fetchone()[0]
            not_done = c.execute("SELECT count(*) FROM jobs WHERE status <> 'done'").fetchone()[0]
            # Jobs that needed more than one attempt: should be 0 on our own server.
            retried = c.execute("SELECT count(*) FROM jobs WHERE attempts > 1").fetchone()[0]
    finally:
        subprocess.run(["docker", "stop", *names], capture_output=True)

    seconds = float(seconds)
    row = {"workers": n, "jobs": jobs, "documents": documents, "seconds": round(seconds, 1),
           "pages_per_min": round(jobs / seconds * 60), "retried": retried,
           "bench_delay": bench_delay(), "started_at": started_at}
    new_file = not RESULTS.exists()
    with open(RESULTS, "a", newline="") as f:
        writer = csv.DictWriter(f, COLUMNS)
        if new_file:
            writer.writeheader()
        writer.writerow(row)
    warning = f"; {not_done} jobs not done!" if not_done else ""
    print(f"{n} worker(s): {jobs} jobs, {documents} documents in {seconds:.1f} s = "
          f"{row['pages_per_min']} pages/min, {retried} retried{warning}")


if __name__ == "__main__":
    main()
