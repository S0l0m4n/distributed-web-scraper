"""Tests for the worker (scraper/worker.py): its heartbeat, against the test database,
and how it spots an alias (another name for a page)."""
from pathlib import Path
from types import SimpleNamespace

from scraper.config import load_sites
from scraper.worker import HEARTBEAT_EVERY, alias_of, heartbeat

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
