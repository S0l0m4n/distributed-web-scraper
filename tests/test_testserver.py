"""Tests for the test server (testserver/main.py), run in-process with FastAPI's TestClient.

No database, no Docker, no real waiting: the server's waits are recorded instead of slept.
Run alone with: pytest tests/test_testserver.py -v
"""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import testserver.main as server
from scraper.config import load_sites
from scraper.extract import make_document
from scraper.links import extract_links, link_kind
from scraper.robots import rules_from

BASE = "http://testserver:8080"
NOW = datetime(2026, 12, 3, 23, 0, tzinfo=timezone.utc)


@pytest.fixture
def waits(monkeypatch):
    """The waits the server asked for, in order (none actually happen)."""
    asked = []

    async def record(seconds):
        asked.append(seconds)

    monkeypatch.setattr(server, "pause", record)
    return asked


@pytest.fixture
def client(waits):
    server.reset()  # each test starts with fresh counters and no edit
    return TestClient(server.app, base_url=BASE)


def document(client, path, site):
    """GET a page and clean it into a Document the way a worker would."""
    resp = client.get(path)
    assert resp.status_code == 200
    return make_document(resp.text, BASE + path, site, load_sites()[site], NOW)


def test_robots_txt_allows_everything(client):
    resp = client.get("/robots.txt")
    rules = rules_from(resp.status_code, resp.text)
    assert rules.can_fetch("OnRampScraperBot/0.1", BASE + "/faults/500")


def test_429_and_503_fail_once_then_answer(client):
    first = client.get("/faults/429")
    assert (first.status_code, first.headers["Retry-After"]) == (429, "5")
    assert client.get("/faults/429").status_code == 200
    assert [client.get("/faults/503").status_code for _ in range(2)] == [503, 200]


def test_timeout_page_is_too_slow_twice_then_answers_at_once(client, waits):
    assert all(client.get("/faults/timeout").status_code == 200 for _ in range(3))
    assert waits == [15, 15]  # longer than the worker's 10 s timeout; the third: no wait


def test_500_page_always_fails(client):
    assert [client.get("/faults/500").status_code for _ in range(3)] == [500, 500, 500]


def test_reset_starts_the_faults_again(client):
    client.get("/faults/429")
    assert client.get("/faults/429").status_code == 200
    client.post("/reset")
    assert client.get("/faults/429").status_code == 429


def test_editing_the_test_stew_changes_its_content_hash(client):
    before = document(client, "/recipes/test-stew", "testfaults")
    client.post("/recipes/test-stew/edit")
    after = document(client, "/recipes/test-stew", "testfaults")
    assert (before.recipe.cook_min, after.recipe.cook_min) == (60, 45)
    assert before.content_hash != after.content_hash


def test_benchmark_list_pages_link_50_pages_and_the_next_list(client):
    links = extract_links(client.get("/bench/list/1").text, BASE + "/bench/list/1")
    assert links[:2] == [BASE + "/bench/recipe/1", BASE + "/bench/recipe/2"]
    assert len([u for u in links if "/bench/recipe/" in u]) == 50
    assert BASE + "/bench/list/2" in links
    last = client.get("/bench/list/12").text
    assert "/bench/recipe/600" in last and "/bench/list/13" not in last
    assert client.get("/bench/list/13").status_code == 404


def test_benchmark_pages_are_distinct_copies_of_real_wikibooks_pages(client, waits):
    first = document(client, "/bench/recipe/1", "bench")
    second = document(client, "/bench/recipe/2", "bench")
    assert (first.title, second.title) == ("Benchmark 1: Guacamole I",
                                           "Benchmark 2: Banana Bread I")
    assert len(first.recipe.ingredients) == 9  # the whole real page is cleaned
    third = document(client, "/bench/recipe/3", "bench")  # Guacamole again, another number
    assert first.content_hash != third.content_hash
    assert waits == [0.3] * 3  # every reply waits BENCH_DELAY
    assert client.get("/bench/recipe/601").status_code == 404


def test_the_sites_follow_the_test_servers_links():
    sites = load_sites()
    bench, faults = sites["bench"], sites["testfaults"]
    assert link_kind(BASE + "/bench/recipe/7", bench) == "content"
    assert link_kind(BASE + "/bench/list/2", bench) == "pagination"
    assert link_kind("https://en.wikibooks.org/wiki/Cookbook:Avocado", bench) is None
    assert link_kind(BASE + "/faults/429", faults) == "content"
    assert link_kind(BASE + "/recipes/test-stew", faults) == "content"


def test_a_fault_page_is_the_same_every_time_it_answers(client):
    # Otherwise every re-scrape would make a new version of it.
    assert client.get("/faults/slow").text == client.get("/faults/slow").text
