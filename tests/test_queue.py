"""Tests for the job queue (scraper/queue.py) and page saving (scraper/db.py)."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from scraper.db import save_page
from scraper.queue import LostJob, claim, finish, queue_links
from scraper.start import start_scrape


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
    assert job1.id != job2.id
    assert claim(conn, "w1") is None  # nothing left


def test_job_with_live_lease_is_not_claimed_again(conn):
    add_jobs(conn, "http://a")
    claim(conn, "w1")
    assert claim(conn, "w2") is None


def test_job_with_expired_lease_is_reclaimed(conn):
    add_jobs(conn, "http://a")
    job = claim(conn, "w1")
    job_id, attempts = job.id, job.attempts
    assert attempts == 1

    expire_leases(conn)  # w1 died
    reclaimed = claim(conn, "w2")

    assert reclaimed is not None
    assert reclaimed.id == job_id
    assert reclaimed.attempts == 2  # the takeover counts as an attempt
    worker, error = conn.execute(
        "SELECT worker_id, last_error FROM jobs WHERE id = %s", (job_id,)
    ).fetchone()
    assert worker == "w2"
    assert error == "worker lost (lease expired)"


def test_worker_that_lost_its_job_cannot_finish_it(conn):
    add_jobs(conn, "http://a")
    job_id = claim(conn, "w1").id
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


# --- queue_links: child jobs within the scrape's limits ---

def new_scrape(conn, max_pages=50, max_depth=1):
    """Start a scrape of a demo site with one start URL. Returns its id."""
    sites = {"demo": {"start_urls": ["https://x.com/list"],
                      "max_pages": max_pages, "max_depth": max_depth}}
    return start_scrape(conn, "demo", sites)


def parent(scrape_id, depth):
    """The job whose page the links were found on (queue_links reads only these fields)."""
    return SimpleNamespace(scrape_id=scrape_id, site="demo", depth=depth)


def queued(conn):
    """Every job except the start job (always the first row), as (url, depth)."""
    return conn.execute("SELECT url, depth FROM jobs ORDER BY id OFFSET 1").fetchall()


def test_pagination_keeps_depth_and_content_adds_one_up_to_max_depth(conn):
    sid = new_scrape(conn, max_depth=1)
    queue_links(conn, parent(sid, 0), [("https://x.com/list?page=2", "pagination"),
                                       ("https://x.com/a", "content")])
    # From a depth-1 page: the content link would be depth 2, past max_depth.
    queue_links(conn, parent(sid, 1), [("https://x.com/list?page=3", "pagination"),
                                       ("https://x.com/b", "content")])
    assert queued(conn) == [("https://x.com/list?page=2", 0), ("https://x.com/a", 1),
                            ("https://x.com/list?page=3", 1)]


def test_nothing_is_queued_beyond_max_pages(conn):
    sid = new_scrape(conn, max_pages=3)  # the start job already counts as 1
    links = [(f"https://x.com/{n}", "content") for n in range(5)]
    assert queue_links(conn, parent(sid, 0), links) == 2
    count = conn.execute("SELECT count(*) FROM jobs WHERE scrape_id = %s", (sid,)).fetchone()[0]
    assert count == 3


def test_a_url_already_in_the_scrape_is_not_queued_again(conn):
    sid = new_scrape(conn)
    links = [("https://x.com/a", "content")]
    assert queue_links(conn, parent(sid, 0), links) == 1
    assert queue_links(conn, parent(sid, 0), links) == 0  # found again on another page
    assert queue_links(conn, parent(sid, 0), [("https://x.com/list", "content")]) == 0
