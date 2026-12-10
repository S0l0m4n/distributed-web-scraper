"""Tests for saving fetches and document versions (scraper/store.py), against the
test database."""
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from scraper.extract import make_document, rejection_reason
from scraper.store import blocks_text, reject, save_fetch, save_version

URL = "https://example.com/soup"
NOW = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)
SOUP = """<html><body><h1>Soup</h1>
  <h2>Ingredients</h2><ul><li><a href="/salt">Salt</a></li><li>Water</li></ul>
  <h2>Method</h2>
  <table><tr><th>Step</th><th>Minutes</th></tr><tr><td>Boil</td><td>10</td></tr></table>
  <p>Add more <a href="/salt">salt</a> to taste.</p>
</body></html>"""


def new_scrape(conn):
    return conn.execute(
        "INSERT INTO scrapes (site, max_pages, max_depth) VALUES ('demo', 10, 1) RETURNING id"
    ).fetchone()[0]


def document(html=SOUP):
    return make_document(html, URL, "demo", {}, NOW)


def versions(conn):
    return conn.execute(
        "SELECT version, title, content_hash FROM document_versions ORDER BY version"
    ).fetchall()


def test_a_repeat_in_the_same_scrape_overwrites_the_fetch_and_a_new_scrape_adds_one(conn):
    first, second = new_scrape(conn), new_scrape(conn)
    page1, fetch1 = save_fetch(conn, URL, "demo", first, 503, NOW, "<p>old</p>")
    page2, fetch2 = save_fetch(conn, URL, "demo", first, 200, NOW, "<p>new</p>")  # job ran twice
    assert (page2, fetch2) == (page1, fetch1)  # same page, same fetch: overwritten

    page3, fetch3 = save_fetch(conn, URL, "demo", second, 200, NOW, "<p>newer</p>")
    assert page3 == page1 and fetch3 != fetch1  # same page, new fetch for the new scrape
    assert conn.execute(
        "SELECT scrape_id, status_code, html FROM fetches ORDER BY id"
    ).fetchall() == [(first, 200, "<p>new</p>"), (second, 200, "<p>newer</p>")]


def test_the_first_document_is_version_1_with_its_tables_and_links(conn):
    page_id, fetch_id = save_fetch(conn, URL, "demo", new_scrape(conn), 200, NOW, SOUP)
    doc = document()
    assert save_version(conn, page_id, fetch_id, doc) == 1
    assert versions(conn) == [(1, "Soup", doc.content_hash)]

    assert conn.execute("SELECT position, header, rows FROM doc_tables").fetchall() == [
        (0, ["Step", "Minutes"], [["Boil", "10"]])]  # JSONB comes back as Python lists
    assert conn.execute("SELECT position, url, text FROM doc_links ORDER BY position").fetchall() \
        == [(0, "https://example.com/salt", "Salt"), (1, "https://example.com/salt", "salt")]
    fetch_of_version = conn.execute("SELECT fetch_id FROM document_versions").fetchone()[0]
    assert fetch_of_version == fetch_id  # the raw HTML this version came from


def test_the_same_content_again_makes_no_new_version(conn):
    page_id, fetch1 = save_fetch(conn, URL, "demo", new_scrape(conn), 200, NOW, SOUP)
    assert save_version(conn, page_id, fetch1, document()) == 1

    _, fetch2 = save_fetch(conn, URL, "demo", new_scrape(conn), 200, NOW, SOUP)  # re-scrape
    assert save_version(conn, page_id, fetch2, document()) is None
    assert [v[0] for v in versions(conn)] == [1]
    assert conn.execute("SELECT count(*) FROM doc_links").fetchone()[0] == 2  # not doubled


def test_changed_content_makes_version_2_and_keeps_version_1(conn):
    page_id, fetch1 = save_fetch(conn, URL, "demo", new_scrape(conn), 200, NOW, SOUP)
    old = document()
    save_version(conn, page_id, fetch1, old)

    edited_html = SOUP.replace("<li>Water</li>", "<li>Stock</li>")
    _, fetch2 = save_fetch(conn, URL, "demo", new_scrape(conn), 200, NOW, edited_html)
    new = document(edited_html)
    assert save_version(conn, page_id, fetch2, new) == 2

    assert versions(conn) == [(1, "Soup", old.content_hash), (2, "Soup", new.content_hash)]
    ingredients = conn.execute(
        "SELECT recipe->'ingredients' FROM document_versions ORDER BY version").fetchall()
    assert ingredients == [(["Salt", "Water"],), (["Salt", "Stock"],)]  # version 1 untouched


def test_a_rejected_document_keeps_its_reason_on_the_fetch_and_has_no_version(conn):
    html = "<html><body><h1>Pancake</h1><p>Flat cakes.</p></body></html>"
    _, fetch_id = save_fetch(conn, URL, "demo", new_scrape(conn), 200, NOW, html)
    with pytest.raises(ValidationError) as e:
        document(html)
    reject(conn, fetch_id, rejection_reason(e.value))

    reason = conn.execute("SELECT rejected FROM fetches").fetchone()[0]
    assert reason.startswith("recipe.ingredients: List should have at least 1 item")
    assert versions(conn) == []


def test_a_reference_document_is_saved_with_its_type_and_no_recipe_fields(conn):
    html = "<html><body><h1>Flour</h1><p>Ground grain.</p></body></html>"
    site = {"recipe_marker": "#catlinks"}  # this page has no marker: a reference
    doc = make_document(html, URL, "demo", site, NOW)
    page_id, fetch_id = save_fetch(conn, URL, "demo", new_scrape(conn), 200, NOW, html)
    assert save_version(conn, page_id, fetch_id, doc) == 1
    assert conn.execute("SELECT doc_type, recipe FROM document_versions").fetchone() \
        == ("reference", None)


def test_content_that_changes_back_is_compared_with_the_latest_version(conn):
    edited_html = SOUP.replace("<li>Water</li>", "<li>Stock</li>")
    for html in (SOUP, edited_html, SOUP):  # A, then B, then A again
        page_id, fetch_id = save_fetch(conn, URL, "demo", new_scrape(conn), 200, NOW, html)
        save_version(conn, page_id, fetch_id, document(html))
    assert [v[0] for v in versions(conn)] == [1, 2, 3]  # A differs from the latest, B


# --- removed pages: marked, never deleted ---

def removed_at(conn):
    return conn.execute("SELECT removed_at FROM pages WHERE url = %s", (URL,)).fetchone()[0]


def test_a_page_that_returns_404_is_marked_removed_and_keeps_its_versions(conn):
    page_id, fetch_id = save_fetch(conn, URL, "demo", new_scrape(conn), 200, NOW, SOUP)
    save_version(conn, page_id, fetch_id, document())
    assert removed_at(conn) is None  # active

    save_fetch(conn, URL, "demo", new_scrape(conn), 404, NOW, "<p>Not found</p>")
    assert removed_at(conn) is not None
    assert [v[0] for v in versions(conn)] == [1]  # the version is kept
    assert conn.execute("SELECT status_code FROM fetches ORDER BY id").fetchall() == [
        (200,), (404,)]  # the 404 response is kept too


def test_a_second_404_keeps_the_first_removed_time(conn):
    save_fetch(conn, URL, "demo", new_scrape(conn), 410, NOW, "<p>Gone</p>")
    first = removed_at(conn)
    save_fetch(conn, URL, "demo", new_scrape(conn), 404, NOW, "<p>Not found</p>")
    assert removed_at(conn) == first


def test_a_removed_page_that_works_again_is_active_again(conn):
    save_fetch(conn, URL, "demo", new_scrape(conn), 404, NOW, "<p>Not found</p>")
    save_fetch(conn, URL, "demo", new_scrape(conn), 200, NOW, SOUP)
    assert removed_at(conn) is None


def test_the_version_keeps_its_plain_text_for_search(conn):
    page_id, fetch_id = save_fetch(conn, URL, "demo", new_scrape(conn), 200, NOW, SOUP)
    doc = document()
    save_version(conn, page_id, fetch_id, doc)
    text = conn.execute("SELECT text FROM document_versions").fetchone()[0]
    # Headings, list items, table column names and cells, paragraphs: in page order.
    assert text.split("\n") == ["Soup", "Ingredients", "Salt", "Water", "Method",
                                 "Step", "Minutes", "Boil", "10", "Add more salt to taste."]
    assert text == blocks_text(doc.blocks)


def test_a_new_version_is_queued_for_chunking_and_an_unchanged_page_is_not(conn):
    scrape_id = new_scrape(conn)
    page_id, fetch_id = save_fetch(conn, URL, "demo", scrape_id, 200, NOW, SOUP)
    save_version(conn, page_id, fetch_id, document())
    save_version(conn, page_id, fetch_id, document())  # same content: no new version
    version_id = conn.execute("SELECT id FROM document_versions").fetchone()[0]
    assert conn.execute("SELECT kind, host, payload, status FROM jobs").fetchall() == [
        ("chunk", "local", {"version_id": version_id}, "queued")]

