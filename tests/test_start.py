"""Tests for starting a scrape (scraper/start.py)."""
import pytest

from scraper.start import start_scrape

SITES = {
    "demo": {
        "start_urls": ["HTTPS://Example.COM/list#top"],  # normalized on the way in
        "max_pages": 50,
        "max_depth": 1,
    }
}


def test_start_creates_a_scrape_and_its_start_jobs(conn):
    scrape_id = start_scrape(conn, "demo", SITES)

    assert conn.execute(
        "SELECT site, max_pages, max_depth FROM scrapes WHERE id = %s", (scrape_id,)
    ).fetchone() == ("demo", 50, 1)
    assert conn.execute(
        "SELECT scrape_id, site, host, url, depth, status FROM jobs"
    ).fetchall() == [(scrape_id, "demo", "example.com", "https://example.com/list", 0, "queued")]


def test_max_pages_override_and_a_second_scrape_queues_the_url_again(conn):
    first = start_scrape(conn, "demo", SITES)
    second = start_scrape(conn, "demo", SITES, max_pages=20)

    assert conn.execute(
        "SELECT max_pages FROM scrapes WHERE id = %s", (second,)
    ).fetchone() == (20,)
    # The seen set is per scrape: the same URL is a new job in a new scrape.
    assert conn.execute(
        "SELECT scrape_id FROM jobs ORDER BY scrape_id"
    ).fetchall() == [(first,), (second,)]


def test_start_sets_the_hosts_request_interval(conn):
    def slots():
        return conn.execute("SELECT host, interval_s FROM domain_slots").fetchall()

    start_scrape(conn, "demo", SITES)  # no request_interval given: the default, 1 s
    assert slots() == [("example.com", 1.0)]

    slower = {"demo": {**SITES["demo"], "request_interval": 2.5}}
    start_scrape(conn, "demo", slower)  # the next scrape picks up an edited sites.yaml
    assert slots() == [("example.com", 2.5)]


def add_page(conn, url, site="demo", removed=False):
    conn.execute(
        "INSERT INTO pages (url, site, removed_at) VALUES (%s, %s, CASE WHEN %s THEN now() END)",
        (url, site, removed),
    )


def test_incremental_scrape_queues_every_known_page_of_the_site(conn):
    add_page(conn, "https://example.com/list")
    add_page(conn, "https://example.com/soup", removed=True)  # re-checked: it may be back
    add_page(conn, "https://other.com/x", site="other")       # another site: not queued

    scrape_id = start_scrape(conn, "demo", SITES, incremental=True)

    assert conn.execute(
        "SELECT kind, max_pages FROM scrapes WHERE id = %s", (scrape_id,)
    ).fetchone() == ("incremental", 2)
    assert conn.execute("SELECT url, depth FROM jobs ORDER BY id").fetchall() == [
        ("https://example.com/list", 0), ("https://example.com/soup", 0)]


def test_incremental_scrape_needs_known_pages(conn):
    with pytest.raises(ValueError, match="run a full scrape first"):
        start_scrape(conn, "demo", SITES, incremental=True)
    assert conn.execute("SELECT count(*) FROM scrapes").fetchone()[0] == 0  # nothing created


# --- seeded scrapes: an explicit list of URLs ---

SEEDED_SITES = {
    "demo": {
        "start_urls": ["https://example.com/list"],
        "max_pages": 50,
        "max_depth": 1,
        "follow": ["^https://example\\.com/recipes/"],
        "exclude": ["^https://example\\.com/recipes/index$"],
    }
}


def test_a_seeded_scrape_queues_exactly_its_new_seeds_at_depth_0(conn):
    add_page(conn, "https://example.com/recipes/known")
    seeds = [
        "https://example.com/recipes/soup",
        "HTTPS://Example.com/recipes/stew#top",   # normalized on the way in
        "https://example.com/recipes/soup",       # a repeat
        "https://example.com/recipes/known",      # already fetched in an earlier scrape
        "https://other.com/recipes/pie",          # another host
        "https://example.com/about",              # matches no follow pattern
        "https://example.com/recipes/index",      # excluded
        "mailto:cook@example.com",                # not a web page
    ]
    scrape_id = start_scrape(conn, "demo", SEEDED_SITES, seeds=seeds)

    assert conn.execute(
        "SELECT kind, max_pages, max_depth FROM scrapes WHERE id = %s", (scrape_id,)
    ).fetchone() == ("seeded", 2, 0)  # room for the seeds only; no links followed
    assert conn.execute("SELECT url, depth FROM jobs ORDER BY id").fetchall() == [
        ("https://example.com/recipes/soup", 0), ("https://example.com/recipes/stew", 0)]


def test_a_seeded_scrape_that_follows_links_needs_max_pages(conn):
    seeds = ["https://example.com/recipes/soup"]
    with pytest.raises(ValueError, match="needs --max-pages"):
        start_scrape(conn, "demo", SEEDED_SITES, seeds=seeds, max_depth=1)
    with pytest.raises(ValueError, match="no seed URL left"):
        start_scrape(conn, "demo", SEEDED_SITES, seeds=["https://other.com/x"])
    assert conn.execute("SELECT count(*) FROM scrapes").fetchone()[0] == 0  # nothing created

    scrape_id = start_scrape(conn, "demo", SEEDED_SITES, seeds=seeds, max_depth=1, max_pages=10)
    assert conn.execute(
        "SELECT max_pages, max_depth FROM scrapes WHERE id = %s", (scrape_id,)
    ).fetchone() == (10, 1)
