"""The browser fetcher (scraper/browser.py) against Site B, the test server's JavaScript pages.

A browser needs a real HTTP server, so the test server runs in a background thread on a
free port. Skipped if Chromium isn't installed (pip install playwright; playwright install
chromium). Run alone with: pytest tests/test_browser.py -v
"""
import socket
import threading
import time
from datetime import datetime, timezone

import pytest
import uvicorn

from scraper.config import load_sites
from scraper.extract import make_document
from scraper.links import extract_links, link_kind

browser = pytest.importorskip("scraper.browser")

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
BAKEWELL = 52767  # the first recipe in testserver/mealdb.json


@pytest.fixture(scope="module")
def base():
    """The test server's address, running for this file's tests."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # a free port
    server = uvicorn.Server(uvicorn.Config("testserver.main:app", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    try:
        browser.browser()
    except Exception as e:  # Chromium not downloaded
        server.should_exit = True
        pytest.skip(f"no Chromium: {e}")
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True


def test_the_rendered_list_links_every_recipe(base):
    page = browser.fetch_rendered(base + "/spa/")
    site = load_sites()["mealdb"]
    # Site B's patterns name host spa:8080; here the server is on 127.0.0.1.
    links = [u.replace(base, "http://spa:8080") for u in extract_links(page.text, page.url)]
    assert len([u for u in links if link_kind(u, site) == "content"]) == 120


def test_a_rendered_recipe_page_becomes_a_document(base):
    url = f"{base}/spa/recipe/{BAKEWELL}"
    page = browser.fetch_rendered(url)
    assert page.status_code == 200 and "html" in page.headers["Content-Type"]
    doc = make_document(page.text, url, "mealdb", load_sites()["mealdb"], NOW)
    assert doc.title == "Bakewell tart"
    assert doc.recipe.ingredients[0] == "175g/6oz plain flour"
    assert len(doc.recipe.ingredients) == 10 and len(doc.recipe.steps) == 7
