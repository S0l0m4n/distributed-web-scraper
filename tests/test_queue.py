"""Tests for the job queue (scraper/queue.py)."""
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from scraper.queue import (
    MAX_ATTEMPTS,
    LostJob,
    claim,
    enqueue,
    finish,
    queue_links,
    queue_redirect,
    retry,
    seconds_until_free,
)
from scraper.start import start_scrape
from scraper.store import save_fetch

NOW = datetime(2026, 12, 4, 13, 0, tzinfo=timezone.utc)


def add_jobs(conn, *urls):
    """Queue the URLs as depth-0 jobs of a new scrape.

    Each URL's host gets a slot row with interval 0 (no rate limit), so tests about
    leases and ownership can claim one host twice in a row. Rate-limit tests set
    a real interval with slow_down().
    """
    scrape_id = conn.execute(
        "INSERT INTO scrapes (site, max_pages, max_depth) VALUES ('test', 10, 1) RETURNING id"
    ).fetchone()[0]
    for url in urls:
        host = urlsplit(url).netloc
        conn.execute(
            "INSERT INTO domain_slots (host, interval_s) VALUES (%s, 0) ON CONFLICT DO NOTHING",
            (host,),
        )
        conn.execute(
            "INSERT INTO jobs (scrape_id, site, host, url, depth) VALUES (%s, 'test', %s, %s, 0)",
            (scrape_id, host, url),
        )


def expire_leases(conn):
    """Pretend 30 s have passed: every lease is now in the past."""
    conn.execute("UPDATE jobs SET lease_until = now() - interval '1 second'")


def test_two_workers_claiming_at_once_get_different_jobs(conn, conn2):
    # Two hosts: worker 1 holds host a's slot while it claims, so on one host
    # worker 2 would get nothing (see test_a_host_being_booked_is_skipped).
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


# --- retries and the dead-letter queue ---

def job_row(conn, job_id):
    return conn.execute(
        "SELECT status, attempts, last_error FROM jobs WHERE id = %s", (job_id,)
    ).fetchone()


def on_last_attempt(conn):
    """Pretend the job has failed MAX_ATTEMPTS - 1 times: the next claim is its last."""
    conn.execute("UPDATE jobs SET attempts = %s", (MAX_ATTEMPTS - 1,))


def test_a_retried_job_waits_until_its_retry_time(conn):
    add_jobs(conn, "http://a")
    job = claim(conn, "w1")
    assert retry(conn, job, "w1", "HTTP 503", 60) == "queued"
    assert claim(conn, "w1") is None  # not before 60 s from now

    conn.execute("UPDATE jobs SET run_after = now()")  # pretend 60 s passed
    again = claim(conn, "w2")
    assert (again.id, again.attempts) == (job.id, 2)


def test_a_retry_on_the_last_attempt_makes_the_job_dead(conn):
    add_jobs(conn, "http://a")
    on_last_attempt(conn)
    job = claim(conn, "w1")
    assert retry(conn, job, "w1", "HTTP 503", 60) == "dead"
    assert job_row(conn, job.id) == ("dead", MAX_ATTEMPTS, "HTTP 503")
    assert claim(conn, "w1") is None


def test_a_worker_lost_on_the_last_attempt_makes_the_job_dead(conn):
    add_jobs(conn, "http://a")
    on_last_attempt(conn)
    job = claim(conn, "w1")
    expire_leases(conn)  # w1 died

    assert claim(conn, "w2") is None  # not taken over for a 6th attempt
    assert job_row(conn, job.id) == (
        "dead", MAX_ATTEMPTS, "worker lost (lease expired), no attempts left")


def test_a_worker_that_lost_its_job_cannot_retry_it(conn):
    add_jobs(conn, "http://a")
    job = claim(conn, "w1")
    expire_leases(conn)
    claim(conn, "w2")  # w2 takes over

    with pytest.raises(LostJob):
        retry(conn, job, "w1", "timeout", 60)  # too late for w1
    status, worker = conn.execute(
        "SELECT status, worker_id FROM jobs WHERE id = %s", (job.id,)
    ).fetchone()
    assert (status, worker) == ("running", "w2")


def test_a_throttled_host_is_paused_for_every_worker(conn):
    add_jobs(conn, "http://a/1", "http://a/2")  # host a, no rate limit
    job = claim(conn, "w1")
    retry(conn, job, "w1", "HTTP 429", 60, pause_host=True)

    assert claim(conn, "w2") is None  # a/2 is ready, but host a is paused
    assert 59 < seconds_until_free(conn) <= 60


# --- rate limit: one request per interval per host, across all workers ---

def slow_down(conn, host, seconds=60):
    conn.execute("UPDATE domain_slots SET interval_s = %s WHERE host = %s", (seconds, host))


def test_a_host_gets_its_next_job_only_after_its_interval(conn):
    add_jobs(conn, "http://a/1", "http://a/2")
    slow_down(conn, "a", 60)

    assert claim(conn, "w1").url == "http://a/1"
    assert claim(conn, "w2") is None  # a's next slot is 60 s away
    assert 59 < seconds_until_free(conn) <= 60

    conn.execute("UPDATE domain_slots SET next_slot_at = now()")  # pretend 60 s passed
    assert claim(conn, "w2").url == "http://a/2"


def test_a_busy_host_does_not_hold_up_other_hosts(conn):
    add_jobs(conn, "http://a/1", "http://a/2", "http://b/1")
    slow_down(conn, "a", 60)

    assert claim(conn, "w1").url == "http://a/1"
    assert claim(conn, "w2").url == "http://b/1"  # a/2 is older, but host a is busy


def test_a_host_being_booked_is_skipped(conn, conn2):
    add_jobs(conn, "http://a/1", "http://b/1")
    with conn.transaction():
        # Worker 1 is in the middle of booking host a: it holds a's slot row.
        conn.execute("SELECT 1 FROM domain_slots WHERE host = 'a' FOR UPDATE")
        job = claim(conn2, "w2")
    assert job.url == "http://b/1"  # skipped host a without waiting


# --- model jobs: no page, a JSON payload, a pseudo-host's rate limit ---

def model_job(conn, kind="embed", host="voyage:bulk", payload=None, priority=0):
    """Queue a model job on `host`, with a slot row with interval 0 (no rate limit)."""
    conn.execute(
        "INSERT INTO domain_slots (host, interval_s) VALUES (%s, 0) ON CONFLICT DO NOTHING",
        (host,),
    )
    return enqueue(conn, kind, host, payload, priority)


def lease_seconds(conn, job_id):
    return conn.execute(
        "SELECT EXTRACT(EPOCH FROM lease_until - claimed_at) FROM jobs WHERE id = %s", (job_id,)
    ).fetchone()[0]


def test_a_higher_priority_job_is_claimed_before_an_older_one(conn):
    add_jobs(conn, "http://a/1")
    urgent = model_job(conn, "embed_query", "voyage:interactive", priority=10)
    assert claim(conn, "w1").id == urgent
    assert claim(conn, "w1").url == "http://a/1"


def test_a_model_job_gets_a_longer_lease_than_a_fetch(conn):
    add_jobs(conn, "http://a/1")
    model_job(conn)
    fetch, model = claim(conn, "w1"), claim(conn, "w1")
    assert (fetch.kind, lease_seconds(conn, fetch.id)) == ("fetch", 30)
    assert (model.kind, lease_seconds(conn, model.id)) == ("embed", 120)


def test_a_throttled_model_job_pauses_its_pseudo_host_and_ends_dead(conn):
    job_id = model_job(conn, payload={"chunk_ids": [1, 2]})
    job = claim(conn, "w1")
    assert (job.id, job.payload, job.url, job.scrape_id, job.depth) == (
        job_id, {"chunk_ids": [1, 2]}, None, None, None)
    retry(conn, job, "w1", "HTTP 429", 60, pause_host=True)
    model_job(conn)
    assert claim(conn, "w2") is None  # the new job is ready, but voyage:bulk is paused

    conn.execute("UPDATE domain_slots SET next_slot_at = now()")  # pretend 60 s passed
    conn.execute("UPDATE jobs SET run_after = now(), attempts = %s WHERE id = %s",
                 (MAX_ATTEMPTS - 1, job_id))
    job = claim(conn, "w2")
    assert retry(conn, job, "w2", "HTTP 429", 60) == "dead"
    assert job_row(conn, job_id) == ("dead", MAX_ATTEMPTS, "HTTP 429")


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


def test_an_incremental_scrape_queues_no_links(conn):
    sid = new_scrape(conn)
    conn.execute("UPDATE scrapes SET kind = 'incremental' WHERE id = %s", (sid,))
    assert queue_links(conn, parent(sid, 0), [("https://x.com/a", "content")]) == 0
    assert queued(conn) == []  # only the start job


def test_a_seeded_scrape_with_max_depth_0_queues_no_links(conn):
    sid = new_scrape(conn, max_depth=0)
    conn.execute("UPDATE scrapes SET kind = 'seeded' WHERE id = %s", (sid,))
    links = [("https://x.com/list?page=2", "pagination"), ("https://x.com/a", "content")]
    assert queue_links(conn, parent(sid, 0), links) == 0  # not even the pagination link
    assert queued(conn) == []  # only the seed


def test_an_aliases_real_page_is_queued_at_its_depth_even_in_a_full_seeded_scrape(conn):
    sid = new_scrape(conn, max_pages=1, max_depth=0)  # full already: the seed is job 1 of 1
    conn.execute("UPDATE scrapes SET kind = 'seeded' WHERE id = %s", (sid,))
    assert queue_redirect(conn, parent(sid, 0), "https://x.com/real") == 1
    assert queue_redirect(conn, parent(sid, 0), "https://x.com/real") == 0  # seen: once only
    assert queued(conn) == [("https://x.com/real", 0)]


def test_a_url_already_in_the_scrape_is_not_queued_again(conn):
    sid = new_scrape(conn)
    links = [("https://x.com/a", "content")]
    assert queue_links(conn, parent(sid, 0), links) == 1
    assert queue_links(conn, parent(sid, 0), links) == 0  # found again on another page
    assert queue_links(conn, parent(sid, 0), [("https://x.com/list", "content")]) == 0


def test_queueing_links_isnt_blocked_by_another_workers_unsaved_fetch(conn, conn2):
    # Two workers finish pages of the same scrape at once. Each first saves its fetch, which
    # points at the scrapes row (a foreign key) and so holds a light "key share" lock on it
    # until commit. Queueing links then locks the same row; if that lock conflicted with key
    # share, each worker would wait for the other: a deadlock.
    sid = new_scrape(conn)
    with conn.transaction():  # worker 1: fetch saved, not yet committed
        save_fetch(conn, "https://x.com/a", "demo", sid, 200, NOW, "<p>a</p>")
        with conn2.transaction():  # worker 2 queues its links meanwhile
            conn2.execute("SET LOCAL lock_timeout = '1s'")  # fail instead of waiting forever
            assert queue_links(conn2, parent(sid, 0), [("https://x.com/b", "content")]) == 1
