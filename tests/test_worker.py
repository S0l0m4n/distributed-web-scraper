"""Tests for the worker (scraper/worker.py): its heartbeat and how it runs a job of each
kind, against the test database, and how it spots an alias (another name for a page)."""
from pathlib import Path
from types import SimpleNamespace

from scraper.config import load_sites
from scraper.models import Permanent, RateLimited
from scraper.queue import claim, enqueue, seconds_until_free
from scraper.worker import HANDLERS, HEARTBEAT_EVERY, WORKER_ID, alias_of, heartbeat, run_job
from tests.test_chunk import save_bread

FIXTURES = Path(__file__).parent / "fixtures"
WIKI = "https://en.wikibooks.org/wiki/"


def last_seen(conn):
    return conn.execute("SELECT worker_id, last_seen FROM workers").fetchall()


def test_heartbeat_creates_the_row_then_updates_it_at_most_every_few_seconds(conn):
    sent = heartbeat(conn, "w1")
    [(worker, first)] = last_seen(conn)
    assert worker == "w1"

    assert heartbeat(conn, "w1", sent) == sent  # too soon: nothing sent
    assert last_seen(conn) == [("w1", first)]

    heartbeat(conn, "w1", sent - HEARTBEAT_EVERY)  # pretend 5 s have passed
    [(_, later)] = last_seen(conn)
    assert later > first


# --- running a job: the handler for its kind ---

def claim_new_job(conn, kind):
    conn.execute("INSERT INTO domain_slots (host, interval_s) VALUES ('local', 0)")
    enqueue(conn, kind, "local")
    return claim(conn, WORKER_ID)


def job_state(conn, job_id):
    return conn.execute(
        "SELECT status, attempts, last_error FROM jobs WHERE id = %s", (job_id,)
    ).fetchone()


def test_a_job_of_a_kind_with_no_handler_is_dead_at_once(conn):
    job = claim_new_job(conn, "nonsense")
    run_job(conn, job, sites={})
    assert job_state(conn, job.id) == ("dead", 1, "no handler for kind nonsense")


def test_a_model_job_whose_handler_fails_is_queued_for_a_retry(conn, monkeypatch):
    def fails(conn, job, sites):
        raise RuntimeError("bad answer")

    monkeypatch.setitem(HANDLERS, "chunk", fails)
    job = claim_new_job(conn, "chunk")
    run_job(conn, job, sites={})
    assert job_state(conn, job.id) == ("queued", 1, "RuntimeError: bad answer")


def test_a_chunk_job_stores_the_versions_chunks_and_queues_their_embedding(conn):
    conn.execute("INSERT INTO domain_slots (host, interval_s) VALUES ('local', 0)")
    version_id = save_bread(conn)  # queues the chunk job
    run_job(conn, claim(conn, WORKER_ID), sites={})
    large = conn.execute("SELECT count(*) FROM chunks WHERE setting = 'large'").fetchone()[0]
    assert conn.execute("SELECT kind, status FROM jobs ORDER BY id").fetchall() == [
        ("chunk", "done"), ("embed", "queued")] + [("extract", "queued")] * large  # graph
    assert conn.execute("SELECT count(*) FROM chunks WHERE version_id = %s",
                        (version_id,)).fetchone()[0] > 0


def test_a_rate_limited_model_job_pauses_its_pseudo_host(conn, monkeypatch):
    def rate_limited(conn, job, sites):
        raise RateLimited("HTTP 429", retry_after="60")

    monkeypatch.setitem(HANDLERS, "chunk", rate_limited)
    job = claim_new_job(conn, "chunk")
    enqueue(conn, "chunk", "local")  # ready, but its host is paused too
    run_job(conn, job, sites={})
    assert job_state(conn, job.id) == ("queued", 1, "HTTP 429")
    assert claim(conn, WORKER_ID) is None
    assert 59 < seconds_until_free(conn) <= 60


def test_a_model_job_with_a_permanent_error_is_dead_at_once(conn, monkeypatch):
    def bad_request(conn, job, sites):
        raise Permanent("HTTP 400: bad request")

    monkeypatch.setitem(HANDLERS, "chunk", bad_request)
    job = claim_new_job(conn, "chunk")
    run_job(conn, job, sites={})
    assert job_state(conn, job.id) == ("dead", 1, "HTTP 400: bad request")


# --- aliases: a MediaWiki redirect answers 200 at its own URL with the real page's content ---

def response(html, url):
    """What alias_of reads from a requests response."""
    return SimpleNamespace(text=html, url=url, headers={"Content-Type": "text/html"})


def canonical(url):
    return f'<html><head><link rel="canonical" href="{url}"></head><body></body></html>'


def test_a_document_whose_canonical_link_names_another_page_is_an_alias():
    site = load_sites()["wikibooks"]
    resp = response(canonical(WIKI + "Cookbook:Agar_Jelly"), WIKI + "Cookbook:Agar_jelly")
    assert alias_of(resp, WIKI + "Cookbook:Agar_jelly", site) == WIKI + "Cookbook:Agar_Jelly"


def test_a_real_page_a_list_page_and_a_canonical_link_off_the_site_are_not_aliases():
    site = load_sites()["wikibooks"]
    html = (FIXTURES / "wikibooks_guacamole.html").read_text(encoding="utf-8")
    url = WIKI + "Cookbook:Guacamole_I"
    assert alias_of(response(html, url), url, site) is None  # names itself

    # A category's later pages name its first page: not a document, so never checked.
    html = (FIXTURES / "wikibooks_category_recipes.html").read_text(encoding="utf-8")
    url = WIKI + "Category:Recipes?pagefrom=Boeuf"
    assert alias_of(response(html, url), url, site) is None

    url = WIKI + "Cookbook:Flour"
    off_site = canonical("https://www.example.com/wiki/Cookbook:Flour")
    assert alias_of(response(off_site, url), url, site) is None  # never discard a document
