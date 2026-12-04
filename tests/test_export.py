"""Tests for the export (scraper/export.py), against the test database."""
import json
from datetime import datetime, timedelta, timezone

from scraper.export import export
from scraper.extract import make_document
from scraper.store import save_fetch, save_version

URL = "https://example.com/stew"
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
STEW = "<html><body><h1>Stew</h1><h2>Ingredients</h2><ul><li>{meat}</li></ul></body></html>"


def scrape_once(conn, meat, when):
    scrape = conn.execute("INSERT INTO scrapes (site, max_pages, max_depth) "
                          "VALUES ('demo', 10, 1) RETURNING id").fetchone()[0]
    html = STEW.format(meat=meat)
    page_id, fetch_id = save_fetch(conn, URL, "demo", scrape, 200, when, html)
    save_version(conn, page_id, fetch_id, make_document(html, URL, "demo", {}, when))


def test_a_page_with_two_versions_is_one_line_with_both_oldest_first(conn, tmp_path):
    scrape_once(conn, "beef", NOW)
    scrape_once(conn, "lamb", NOW + timedelta(days=1))
    assert export(conn, tmp_path) == {"demo": 1}

    lines = (tmp_path / "demo.jsonl").read_text().splitlines()
    assert len(lines) == 1
    page = json.loads(lines[0])
    assert (page["url"], page["site"], page["removed_at"]) == (URL, "demo", None)
    assert [v["version"] for v in page["versions"]] == [1, 2]
    assert [v["recipe"]["ingredients"] for v in page["versions"]] == [["beef"], ["lamb"]]
    assert page["versions"][0]["scraped_at"] == NOW.isoformat()
    assert "| demo | 1 | 1 |" in (tmp_path / "README.md").read_text()


def test_a_site_with_no_documents_gets_an_empty_file(conn, tmp_path):
    assert export(conn, tmp_path, ["wikibooks"]) == {"wikibooks": 0}
    assert (tmp_path / "wikibooks.jsonl").read_text() == ""
