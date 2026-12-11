"""Tests for the web API (api/), against the test database.

TestClient calls the app in-process, without a server. The app's database connection is
swapped for the test's `conn`, and documents are built from the saved Wikibooks pages.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import jwt
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import api.auth
import scraper.answer
import scraper.retrieve
from api.auth import require_admin, require_viewer
from api.main import app, get_conn, get_conn_or_none
from scraper import models
from scraper.config import load_sites
from scraper.extract import make_document
from scraper.graph_retrieve import HUB
from scraper.queue import claim
from scraper.store import save_fetch, save_version
from scraper.worker import WORKER_ID, run_job
from tests.test_graph_retrieve import chunk, edge, hub, node
from tests.test_models import FakeClaude
from tests.test_retrieve import add_version, cache, vec

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
WIKI = "https://en.wikibooks.org/wiki/"
GUACAMOLE = WIKI + "Cookbook:Guacamole_I"
BANANA = WIKI + "Cookbook:Banana_Bread_I"
SECRET = "test-secret-at-least-32-bytes-long"
REAL_WAIT = scraper.answer.wait_for


@pytest.fixture
def client(conn, monkeypatch):
    monkeypatch.setenv("JWT_SECRET", SECRET)
    monkeypatch.setenv("ADMIN_PASSWORD", "admin-pw")
    monkeypatch.setenv("VIEWER_PASSWORD", "viewer-pw")
    monkeypatch.setattr(api.auth, "BCRYPT_ROUNDS", 4)  # the cheapest cost: fast tests
    api.auth.seed_users(conn)
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[get_conn_or_none] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def login(client, name, password):
    return client.post("/auth/login", data={"username": name, "password": password})


@pytest.fixture
def admin(client):
    token = login(client, "admin", "admin-pw").json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def viewer(client):
    token = login(client, "viewer", "viewer-pw").json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def new_scrape(conn, site="wikibooks"):
    return conn.execute("INSERT INTO scrapes (site, max_pages, max_depth) VALUES (%s, 10, 1)"
                        " RETURNING id", (site,)).fetchone()[0]


def add_document(conn, url, html, site="wikibooks", status_code=200):
    """Fetch, clean and store a page as the next scrape would. Returns its page id."""
    page_id, fetch_id = save_fetch(conn, url, site, new_scrape(conn, site), status_code,
                                   NOW, html)
    settings = load_sites().get(site, {})
    save_version(conn, page_id, fetch_id, make_document(html, url, site, settings, NOW))
    return page_id


def fixture_html(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def recipe_page(title, ingredients, text=""):
    items = "".join(f"<li>{i}</li>" for i in ingredients)
    return (f"<html><body><h1>{title}</h1><p>{text}</p>"
            f"<h2>Ingredients</h2><ul>{items}</ul></body></html>")


# --- login and roles ---

def test_login_gives_a_token_and_a_wrong_password_is_refused(client):
    r = login(client, "viewer", "viewer-pw")
    assert r.status_code == 200
    claims = jwt.decode(r.json()["access_token"], SECRET, algorithms=["HS256"])
    assert (claims["sub"], claims["role"]) == ("viewer", "viewer")
    assert login(client, "viewer", "wrong").status_code == 401
    assert login(client, "nobody", "viewer-pw").status_code == 401


def test_endpoints_need_a_valid_token(client):
    assert client.get("/documents").status_code == 401  # no token
    forged = jwt.encode({"sub": "admin", "role": "admin"}, "x" * 32, "HS256")  # another key
    expired = api.auth.make_token("admin", "admin", hours=-1)
    for token in (forged, expired, "garbage"):
        r = client.get("/documents", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401, token


def test_swagger_labels_match_the_role_each_endpoint_needs(client):
    paths = client.get("/openapi.json").json()["paths"]  # what Swagger shows
    roles = {}
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue  # Swagger's own pages
        needs = {d.call for d in route.dependant.dependencies}
        role = ("admin" if require_admin in needs else
                "viewer" if require_viewer in needs else "public")
        for method in route.methods:
            summary = paths[route.path][method.lower()]["summary"]
            labels = {"admin": "🔴 admin", "public": "⚪ public"}
            if role in labels:
                assert summary.endswith(labels[role]), (method, route.path, summary)
            else:  # viewer: no label
                assert not summary.endswith(tuple(labels.values())), (method, route.path, summary)
            roles[role] = roles.get(role, 0) + 1
    assert roles == {"public": 2, "viewer": 13, "admin": 3}


def test_viewers_cannot_use_admin_endpoints_but_admins_can_use_viewer_ones(client, viewer, admin):
    assert client.post("/scrapes", json={"site": "wikibooks"}, headers=viewer).status_code == 403
    assert client.get("/dlq", headers=viewer).status_code == 403
    assert client.post("/dlq/1/retry", headers=viewer).status_code == 403
    assert client.get("/documents", headers=viewer).status_code == 200
    assert client.get("/documents", headers=admin).status_code == 200


# --- health and workers ---

def test_sites_lists_the_site_names(client, viewer):
    assert client.get("/sites", headers=viewer).json() == sorted(load_sites())
    assert "wikibooks" in client.get("/sites", headers=viewer).json()


def test_health_is_public_and_counts_the_queue_and_active_workers(client, conn):
    sid = new_scrape(conn)
    for n, st in enumerate(["queued", "queued", "running", "dead", "done"]):
        conn.execute("INSERT INTO jobs (scrape_id, site, host, url, depth, status)"
                     " VALUES (%s, 'wikibooks', 'h', %s, 0, %s)", (sid, f"http://h/{n}", st))
    conn.execute("INSERT INTO workers (worker_id) VALUES ('w-alive')")
    conn.execute("INSERT INTO workers (worker_id, last_seen)"
                 " VALUES ('w-gone', now() - interval '60 seconds')")  # killed a minute ago
    r = client.get("/health")  # no token
    assert r.status_code == 200
    assert r.json() == {"database": "ok", "queue_length": 2, "running": 1, "dead": 1,
                        "active_workers": 1}


def test_health_answers_503_without_a_database(client):
    app.dependency_overrides[get_conn_or_none] = lambda: None  # connecting failed
    assert client.get("/health").status_code == 503


def test_workers_lists_active_workers_first(client, conn, viewer):
    conn.execute("INSERT INTO workers (worker_id, last_seen)"
                 " VALUES ('w-gone', now() - interval '60 seconds')")
    conn.execute("INSERT INTO workers (worker_id) VALUES ('w-alive')")
    rows = client.get("/workers", headers=viewer).json()
    assert [(w["worker_id"], w["active"]) for w in rows] == [("w-alive", True), ("w-gone", False)]


# --- scrapes ---

def test_admin_starts_a_full_scrape(client, conn, admin):
    r = client.post("/scrapes", json={"site": "wikibooks", "max_pages": 5}, headers=admin)
    assert r.status_code == 201
    body = r.json()
    assert (body["site"], body["kind"], body["max_pages"]) == ("wikibooks", "full", 5)
    assert body["jobs"]["queued"] == 1 and not body["finished"]  # the start URL
    urls = conn.execute("SELECT url FROM jobs WHERE scrape_id = %s", (body["id"],)).fetchall()
    assert urls == [(WIKI + "Category:Recipes",)]


def test_incremental_scrape_needs_known_pages_and_unknown_sites_are_404(client, conn, admin):
    r = client.post("/scrapes", json={"site": "wikibooks", "kind": "incremental"}, headers=admin)
    assert r.status_code == 409
    add_document(conn, GUACAMOLE, fixture_html("wikibooks_guacamole.html"))
    r = client.post("/scrapes", json={"site": "wikibooks", "kind": "incremental"}, headers=admin)
    assert r.status_code == 201 and r.json()["kind"] == "incremental"
    assert client.post("/scrapes", json={"site": "nope"}, headers=admin).status_code == 404


def test_scrape_progress_shows_counts_errors_and_rejections(client, conn, viewer):
    sid = new_scrape(conn)
    for n, (st, err) in enumerate([("done", None), ("dead", "HTTP 503"), ("queued", None)]):
        conn.execute("INSERT INTO jobs (scrape_id, site, host, url, depth, status, last_error)"
                     " VALUES (%s, 'wikibooks', 'h', %s, 0, %s, %s)",
                     (sid, f"http://h/{n}", st, err))
    _, fetch_id = save_fetch(conn, WIKI + "Cookbook:Pancake", "wikibooks", sid, 200, NOW, "<p/>")
    conn.execute("UPDATE fetches SET rejected = 'recipe.ingredients: too short' WHERE id = %s",
                 (fetch_id,))

    body = client.get(f"/scrapes/{sid}", headers=viewer).json()
    assert body["jobs"] == {"queued": 1, "running": 0, "done": 1, "skipped": 0, "removed": 0,
                            "dead": 1}
    assert body["finished"] is False
    assert [(e["url"], e["error"]) for e in body["errors"]] == [("http://h/1", "HTTP 503")]
    assert [r["reason"] for r in body["rejections"]] == ["recipe.ingredients: too short"]
    listed = client.get("/scrapes", headers=viewer).json()
    assert [(s["id"], s["error_count"], s["rejection_count"]) for s in listed] == [(sid, 1, 1)]
    assert client.get("/scrapes/999", headers=viewer).status_code == 404


# --- pages and documents ---

def test_documents_list_filters_by_site_and_removed_and_paginates(client, conn, viewer):
    add_document(conn, GUACAMOLE, fixture_html("wikibooks_guacamole.html"))
    add_document(conn, BANANA, fixture_html("wikibooks_banana_bread.html"))
    add_document(conn, "https://example.com/soup", recipe_page("Soup", ["water"]), site="demo")
    save_fetch(conn, BANANA, "wikibooks", new_scrape(conn), 404, NOW, "gone")  # removed

    def titles(**params):
        body = client.get("/documents", params=params, headers=viewer).json()
        return body["total"], [d["title"] for d in body["documents"]]

    assert titles() == (3, ["Banana Bread I", "Guacamole I", "Soup"])  # by title across sites
    assert titles(site="wikibooks") == (2, ["Banana Bread I", "Guacamole I"])
    assert titles(site="wikibooks", page_size=1, page=2) == (2, ["Guacamole I"])
    assert titles(removed=True) == (1, ["Banana Bread I"])
    assert titles(removed=False)[0] == 2


def test_a_document_in_full_with_blocks_recipe_tables_and_links(client, conn, viewer):
    page_id = add_document(conn, BANANA, fixture_html("wikibooks_banana_bread.html"))
    doc = client.get(f"/documents/{page_id}", headers=viewer).json()
    assert (doc["id"], doc["url"], doc["version"]) == (page_id, BANANA, 1)
    assert doc["blocks"][0] == {"type": "heading", "level": 1, "text": "Cookbook:Banana Bread I"}
    assert doc["recipe"]["total_min"] == 60
    assert doc["tables"][1]["header"][-1] == "Baker's % (optional)"
    assert [link["position"] for link in doc["links"]] == list(range(len(doc["links"])))


def test_older_versions_and_the_version_history(client, conn, viewer):
    url = "https://example.com/soup"
    page_id = add_document(conn, url, recipe_page("Soup", ["water"]), site="demo")
    add_document(conn, url, recipe_page("Soup", ["stock"]), site="demo")  # edited

    current = client.get(f"/documents/{page_id}", headers=viewer).json()
    first = client.get(f"/documents/{page_id}", params={"version": 1}, headers=viewer).json()
    assert (current["version"], current["recipe"]["ingredients"]) == (2, ["stock"])
    assert (first["version"], first["recipe"]["ingredients"]) == (1, ["water"])
    history = client.get(f"/documents/{page_id}/versions", headers=viewer).json()
    assert [v["version"] for v in history] == [1, 2]
    assert history[0]["content_hash"] != history[1]["content_hash"]


def test_unknown_documents_versions_and_pages_are_404(client, conn, viewer):
    page_id = add_document(conn, GUACAMOLE, fixture_html("wikibooks_guacamole.html"))
    for path in ["/documents/999", "/documents/999/versions", "/pages/999/raw",
                 f"/documents/{page_id}?version=5"]:
        assert client.get(path, headers=viewer).status_code == 404, path


def test_raw_page_gives_the_html_and_fetch_details(client, conn, viewer):
    html = fixture_html("wikibooks_guacamole.html")
    page_id = add_document(conn, GUACAMOLE, html)
    raw = client.get(f"/pages/{page_id}/raw", headers=viewer).json()
    assert (raw["url"], raw["status_code"], raw["rejected"]) == (GUACAMOLE, 200, None)
    assert raw["html"] == html


# --- search ---

def search(client, headers, **params):
    return client.get("/search", params=params, headers=headers).json()


def test_search_matches_word_stems_and_highlights_them(client, conn, viewer):
    page_id = add_document(conn, GUACAMOLE, fixture_html("wikibooks_guacamole.html"))
    add_document(conn, BANANA, fixture_html("wikibooks_banana_bread.html"))
    for q in ("avocado", "avocados"):  # the page says "avocados"; same stem
        body = search(client, viewer, q=q)
        assert body["total"] == 1
        hit = body["results"][0]
        assert (hit["id"], hit["title"]) == (page_id, "Guacamole I")
        assert "<mark>avocados</mark>" in hit["snippet"].lower()


def test_search_site_filter(client, conn, viewer):
    add_document(conn, GUACAMOLE, fixture_html("wikibooks_guacamole.html"))
    add_document(conn, "https://example.com/dip", recipe_page("Dip", ["avocado"]), site="demo")
    assert search(client, viewer, q="avocado")["total"] == 2
    hits = search(client, viewer, q="avocado", site="demo")["results"]
    assert [h["title"] for h in hits] == ["Dip"]


def test_search_looks_only_at_current_versions(client, conn, viewer):
    url = "https://example.com/soup"
    add_document(conn, url, recipe_page("Soup", ["water"]), site="demo")
    add_document(conn, url, recipe_page("Soup", ["stock"]), site="demo")
    assert search(client, viewer, q="water")["total"] == 0  # only in version 1
    assert search(client, viewer, q="stock")["total"] == 1


def test_odd_search_input_is_not_an_error(client, conn, viewer):
    add_document(conn, GUACAMOLE, fixture_html("wikibooks_guacamole.html"))
    for q in ['&|!(', '"unclosed', "-", "avocado OR"]:
        assert client.get("/search", params={"q": q}, headers=viewer).status_code == 200, q


def test_search_ranks_ingredients_and_method_above_other_mentions(client, conn, viewer):
    # Pages of the same length. "lemon" twice in a paragraph still ranks below once in the
    # ingredients (which also counts once as page text), and that below the title.
    mention = add_document(conn, "https://example.com/a", recipe_page(
        "Soup", ["salt"], "Pairs with lemon pasta and lemon salad."), site="demo")
    ingredient = add_document(conn, "https://example.com/b", recipe_page(
        "Pasta", ["lemon"], "Pairs with green pasta and green salad."), site="demo")
    title = add_document(conn, "https://example.com/c", recipe_page(
        "Lemon", ["salt"], "Pairs with green pasta and green salad."), site="demo")
    ids = [hit["id"] for hit in search(client, viewer, q="lemon")["results"]]
    assert ids == [title, ingredient, mention]


def test_search_snippets_escape_html_from_scraped_pages(client, conn, viewer):
    text = "Use 2 spoons &amp; 1 cup &lt; 3 lemons."  # shows on the page as: & ... <
    add_document(conn, "https://example.com/x", recipe_page("X", ["salt"], text), site="demo")
    snippet = search(client, viewer, q="spoons")["results"][0]["snippet"]
    assert "<mark>spoons</mark> &amp; 1 cup &lt; 3 lemons." in snippet  # starts at the match

    # Tag-shaped text: Postgres skips it (and the word inside) when indexing and in
    # snippets, so it can't be searched for. Whatever else is found, no raw tag comes out.
    text = "Serve with &lt;script&gt;alert(1)&lt;/script&gt; and lemon."  # shows as <script>
    add_document(conn, "https://example.com/y", recipe_page("Y", ["salt"], text), site="demo")
    assert search(client, viewer, q="alert")["total"] == 0
    snippets = [hit["snippet"] for hit in search(client, viewer, q="lemon")["results"]]
    assert len(snippets) == 2 and not any("<script>" in s for s in snippets)


# --- dead-letter queue ---

def test_dlq_lists_dead_jobs_and_a_retried_job_can_be_claimed_again(client, conn, admin):
    sid = new_scrape(conn)
    conn.execute("INSERT INTO domain_slots (host, interval_s) VALUES ('h', 0)")
    job_id = conn.execute(
        "INSERT INTO jobs (scrape_id, site, host, url, depth, status, attempts, last_error)"
        " VALUES (%s, 'wikibooks', 'h', 'http://h/x', 0, 'dead', 5, 'HTTP 500') RETURNING id",
        (sid,)).fetchone()[0]

    body = client.get("/dlq", headers=admin).json()
    assert body["total"] == 1
    assert (body["jobs"][0]["id"], body["jobs"][0]["last_error"]) == (job_id, "HTTP 500")

    r = client.post(f"/dlq/{job_id}/retry", headers=admin)
    assert r.json() == {"id": job_id, "status": "queued"}
    assert client.get("/dlq", headers=admin).json()["total"] == 0
    job = claim(conn, "w1")
    assert (job.id, job.attempts) == (job_id, 1)  # attempts started again from 0


def test_retrying_a_job_that_is_not_dead_is_404(client, conn, admin):
    sid = new_scrape(conn)
    job_id = conn.execute("INSERT INTO jobs (scrape_id, site, host, url, depth)"
                          " VALUES (%s, 'wikibooks', 'h', 'http://h/x', 0) RETURNING id",
                          (sid,)).fetchone()[0]  # queued
    assert client.post(f"/dlq/{job_id}/retry", headers=admin).status_code == 404
    assert client.post("/dlq/999/retry", headers=admin).status_code == 404


def test_a_dead_model_job_is_listed_by_its_kind_without_a_url_and_can_be_retried(
        client, conn, admin):
    job_id = conn.execute(
        "INSERT INTO jobs (kind, host, status, attempts, last_error)"
        " VALUES ('embed', 'voyage:bulk', 'dead', 5, 'HTTP 500') RETURNING id").fetchone()[0]

    [job] = client.get("/dlq", headers=admin).json()["jobs"]
    assert (job["id"], job["kind"], job["url"], job["scrape_id"]) == (job_id, "embed", None, None)
    assert client.post(f"/dlq/{job_id}/retry", headers=admin).json()["status"] == "queued"


def test_hybrid_search_returns_ranked_chunks_with_both_scores_and_the_urls(client, conn, viewer):
    add_version(conn, "https://x.org/sugar", [("hard crack sugar", vec(d0=1))])
    add_version(conn, "https://x.org/eggs", [("hard cooked eggs", vec(d1=1))])
    cache(conn, "hard crack", vec(d0=1), "query")
    assert client.get("/search/hybrid", params={"q": "hard crack"}).status_code == 401
    body = client.get("/search/hybrid", params={"q": "hard crack", "k": 1},
                      headers=viewer).json()
    assert body["urls"] == ["https://x.org/sugar"]
    first = body["chunks"][0]
    assert (first["text"], first["keyword_rank"], first["vector_rank"], first["distance"]) == (
        "hard crack sugar", 1, 1, 0)
    assert first["score"] == pytest.approx(2 / 61)
    assert first["page_id"] == conn.execute(
        "SELECT id FROM pages WHERE url = 'https://x.org/sugar'").fetchone()[0]
    assert len(body["chunks"]) == 2


def test_hybrid_search_is_504_when_no_worker_embeds_the_question(client, conn, viewer,
                                                                 monkeypatch):
    real_wait = scraper.retrieve.wait_for
    monkeypatch.setattr(scraper.retrieve, "wait_for",
                        lambda conn, job_id, timeout: real_wait(conn, job_id, 0.1))
    resp = client.get("/search/hybrid", params={"q": "never asked"}, headers=viewer)
    assert resp.status_code == 504
    assert "not done after" in resp.json()["detail"]
    assert conn.execute("SELECT kind, status FROM jobs").fetchall() == [("embed_query", "queued")]


def run_jobs_then_wait(conn, job_id, timeout):
    """Stands in for answer.wait_for: do the queued jobs here, as a worker would."""
    while (job := claim(conn, WORKER_ID)) is not None:
        run_job(conn, job, sites={})
    REAL_WAIT(conn, job_id, timeout)


@pytest.fixture
def answerable(conn, monkeypatch):
    """A stew page, the question's vector cached, and a fake Claude citing the stew."""
    add_version(conn, "https://x.org/stew", [("Stew > Ingredients\n500 g lamb", vec(d0=1))])
    cache(conn, "What meat is in the stew?", vec(d0=1), "query")
    fake = FakeClaude(text=json.dumps({"refused": False, "claims": [
        {"text": "The stew uses lamb.", "citations": [{"source": 1, "quote": "500 g lamb"}]}]}))
    monkeypatch.setattr(models, "llm_client", lambda: fake)
    conn.execute("INSERT INTO domain_slots (host, interval_s) VALUES ('anthropic:interactive', 0)")


def test_ask_answers_with_checked_citations(client, conn, viewer, answerable, monkeypatch):
    monkeypatch.setattr(scraper.answer, "wait_for", run_jobs_then_wait)
    question = {"question": "What meat is in the stew?"}
    assert client.post("/ask", json=question).status_code == 401
    assert client.post("/ask", json=question | {"mode": "foo"}, headers=viewer).status_code == 422
    body = client.post("/ask", json=question, headers=viewer).json()
    assert body["answer"] == "The stew uses lamb. [1]"
    assert body["refused"] is False
    assert [(c["n"], c["url"], c["quote"]) for c in body["citations"]] == [
        (1, "https://x.org/stew", "500 g lamb")]
    assert body["retrieved_urls"] == ["https://x.org/stew"]


def test_ask_is_504_when_no_worker_answers(client, conn, viewer, answerable, monkeypatch):
    monkeypatch.setattr(scraper.answer, "wait_for",
                        lambda conn, job_id, timeout: REAL_WAIT(conn, job_id, 0.1))
    resp = client.post("/ask", json={"question": "What meat is in the stew?"}, headers=viewer)
    assert resp.status_code == 504
    assert "answer job" in resp.json()["detail"]


def test_ask_rejects_an_unknown_site_and_swagger_offers_the_question_alone(client, viewer):
    resp = client.post("/ask", json={"question": "Any?", "site": "string"}, headers=viewer)
    assert resp.status_code == 422
    assert "unknown site 'string'" in resp.json()["detail"]
    schema = client.get("/openapi.json").json()["components"]["schemas"]["Question"]
    assert schema["examples"] == [
        {"question": "What is the total time for cinnamon banana French toast?"}]



# --- knowledge graph ---

@pytest.fixture
def teriyaki(conn):
    """Scallops -> Teriyaki Sauce -> mirin and salt (a hub). Returns the ids by name."""
    page = chunk(conn, "https://x.org/teriyaki", "¼ cup mirin", vec(d0=1))
    ids = {"sauce": node(conn, "Recipe", "wikibooks:teriyaki sauce", "Teriyaki Sauce",
                         "https://x.org/teriyaki"),
           "scallops": node(conn, "Recipe", "wikibooks:scallops", "Scallops"),
           "mirin": node(conn, "Ingredient", "mirin", "mirin"), "salt": hub(conn, "salt")}
    conn.execute("INSERT INTO kg_alias (node_id, alias) VALUES (%s, 'sweet rice wine')",
                 (ids["mirin"],))
    edge(conn, "REFERS_TO", ids["scallops"], ids["sauce"])
    edge(conn, "USES", ids["sauce"], ids["mirin"], page, "¼ cup mirin", amount="¼ cup")
    edge(conn, "USES", ids["sauce"], ids["salt"])
    return ids


def neighbors(client, headers, node_id, **params):
    return client.get(f"/graph/nodes/{node_id}/neighbors", params=params, headers=headers)


def test_graph_nodes_are_found_by_part_of_a_name_or_by_an_alias(client, viewer, teriyaki):
    def found(q):
        return [(n["id"], n["site"])
                for n in client.get("/graph/nodes", params={"q": q}, headers=viewer).json()]
    assert found("TERI") == [(teriyaki["sauce"], "wikibooks")]
    assert found("rice wine") == [(teriyaki["mirin"], None)]
    assert found("wikibooks") == []  # the site in a recipe's key isn't part of its name
    assert found("%") == []


def test_graph_neighbors_come_with_the_sources_of_each_edge(client, viewer, teriyaki):
    body = neighbors(client, viewer, teriyaki["sauce"]).json()
    assert body["nodes"][0]["name"] == "Teriyaki Sauce"
    assert {n["name"]: n["hop"] for n in body["nodes"]} == {
        "Teriyaki Sauce": 0, "Scallops": 1, "mirin": 1, "salt": 1}
    [mirin] = [e for e in body["edges"] if e["to"] == teriyaki["mirin"]]
    assert (mirin["type"], mirin["from"], mirin["amount"]) == ("USES", teriyaki["sauce"], "¼ cup")
    assert [(e["url"], e["span"]) for e in mirin["evidence"]] == [
        ("https://x.org/teriyaki", "¼ cup mirin")]
    assert neighbors(client, viewer, 0).status_code == 404


def test_graph_depth_2_does_not_cross_a_hub_unless_it_is_the_start(client, viewer, teriyaki):
    two = neighbors(client, viewer, teriyaki["scallops"], depth=2).json()
    assert {n["name"]: n["hop"] for n in two["nodes"]} == {
        "Scallops": 0, "Teriyaki Sauce": 1, "mirin": 2, "salt": 2}  # none of salt's dishes
    assert neighbors(client, viewer, teriyaki["salt"]).json()["total"] > HUB


def test_graph_limit_keeps_facts_before_links_and_says_how_many_there_are(
        client, viewer, teriyaki):
    body = neighbors(client, viewer, teriyaki["sauce"], limit=2).json()
    assert body["total"] == 3
    assert {n["name"] for n in body["nodes"]} == {"Teriyaki Sauce", "mirin", "salt"}
    assert {e["type"] for e in body["edges"]} == {"USES"}  # no edge to a node left out
