"""Tests for the job queue (scraper/queue.py) and page saving (scraper/db.py)."""
from datetime import datetime, timezone

import pytest

from scraper.db import save_page
from scraper.queue import LostJob, claim, finish


def add_jobs(conn, *urls):
    """Queue the URLs as depth-0 jobs of a new scrape."""
    scrape_id = conn.execute(
        "INSERT INTO scrapes (site, max_pages, max_depth) VALUES ('test', 10, 1) RETURNING id"
    ).fetchone()[0]
    for url in urls:
        conn.execute(
            "INSERT INTO jobs (scrape_id, site, host, url, depth) VALUES (%s, 'test', 'x', %s, 0)",
            (scrape_id, url),
        )


def expire_leases(conn):
    """Pretend 30 s have passed: every lease is now in the past."""
    conn.execute("UPDATE jobs SET lease_until = now() - interval '1 second'")


def test_two_workers_claiming_at_once_get_different_jobs(conn, conn2):
    add_jobs(conn, "http://a", "http://b")
    # Worker 1 claims inside an open transaction, so its row lock is still held
    # when worker 2 claims: this is the "same moment" case SKIP LOCKED is for.
    with conn.transaction():
        job1 = claim(conn, "w1")
        job2 = claim(conn2, "w2")
    assert job1 is not None and job2 is not None
    assert job1[0] != job2[0]
    assert claim(conn, "w1") is None  # nothing left


def test_job_with_live_lease_is_not_claimed_again(conn):
    add_jobs(conn, "http://a")
    claim(conn, "w1")
    assert claim(conn, "w2") is None


def test_job_with_expired_lease_is_reclaimed(conn):
    add_jobs(conn, "http://a")
    job_id, _, attempts = claim(conn, "w1")
    assert attempts == 1

    expire_leases(conn)  # w1 died
    reclaimed = claim(conn, "w2")

    assert reclaimed is not None
    assert reclaimed[0] == job_id
    assert reclaimed[2] == 2  # the takeover counts as an attempt
    worker, error = conn.execute(
        "SELECT worker_id, last_error FROM jobs WHERE id = %s", (job_id,)
    ).fetchone()
    assert worker == "w2"
    assert error == "worker lost (lease expired)"


def test_worker_that_lost_its_job_cannot_finish_it(conn):
    add_jobs(conn, "http://a")
    job_id, _, _ = claim(conn, "w1")
    expire_leases(conn)
    claim(conn, "w2")  # w2 takes over

    with pytest.raises(LostJob):
        finish(conn, job_id, "w1", "done")  # too late for w1

    finish(conn, job_id, "w2", "done")
    status, worker = conn.execute(
        "SELECT status, worker_id FROM jobs WHERE id = %s", (job_id,)
    ).fetchone()
    assert (status, worker) == ("done", "w2")


def test_saving_the_same_page_twice_keeps_one_row(conn):
    now = datetime.now(timezone.utc)
    id1 = save_page(conn, "http://a", 200, now, "<p>old</p>")
    id2 = save_page(conn, "http://a", 200, now, "<p>new</p>")

    assert id1 == id2
    rows = conn.execute("SELECT html FROM pages").fetchall()
    assert rows == [("<p>new</p>",)]  # one row, holding the latest fetch
