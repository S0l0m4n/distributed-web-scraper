"""Tests for the web UI (ui/). Streamlit's AppTest runs the app script without a browser:
a test fills in fields, clicks buttons, then checks what's on the page. The API is
replaced by FakeApi below, so no server or database is needed."""
import base64
import json

import pytest
from streamlit.testing.v1 import AppTest

from ui import client
from ui.safe import md, md_snippet, original_page

APP = "../ui/app.py"  # relative to this file


def token_for(role):
    """A token shaped like the API's (header.claims.signature); the UI only reads the role."""
    claims = base64.urlsafe_b64encode(json.dumps({"sub": role, "role": role}).encode())
    return f"e30.{claims.decode().rstrip('=')}.sig"


def fake_login(name, password):
    if password != "pw":
        raise client.ApiError(401, "Wrong user name or password")
    return token_for(name)


SCRAPE = {"id": 14, "site": "wikibooks", "kind": "full", "max_pages": 100, "max_depth": 1,
          "started_at": "2026-12-03T12:02:00+00:00", "finished": False, "finished_at": None,
          "jobs": {"queued": 30, "running": 2, "done": 60, "skipped": 5, "removed": 0,
                   "dead": 3}}

VERSIONS = [  # oldest first, as the API returns them
    {"version": 1, "content_hash": "91bc" * 16, "title": "Lemon Pasta",
     "created_at": "2026-12-02T16:10:00+00:00", "scrape_id": 9,
     "scraped_at": "2026-12-02T16:10:00+00:00"},
    {"version": 2, "content_hash": "3fa2" * 16, "title": "Lemon Pasta",
     "created_at": "2026-12-03T12:05:00+00:00", "scrape_id": 15,
     "scraped_at": "2026-12-03T12:05:00+00:00"},
]


def document(version):
    return {
        "id": 7, "url": "https://example.com/lemon-pasta/", "site": "demo", "title": "Lemon Pasta",
        "version": version, "content_hash": VERSIONS[version - 1]["content_hash"],
        "scraped_at": VERSIONS[version - 1]["scraped_at"], "removed_at": None,
        "scrape_id": VERSIONS[version - 1]["scrape_id"],
        "recipe": {"ingredients": ["200 g spaghetti", "1 lemon"],
                   "steps": ["Boil the pasta.", "Add the *lemon*."],
                   "servings": "4", "prep_min": None, "cook_min": 15, "total_min": 25,
                   "category": "Main", "cuisine": None, "tags": ["pasta", "quick"],
                   "image_url": None, "extra": {}},
        "blocks": [{"type": "heading", "level": 2, "text": "Ingredients"},
                   {"type": "paragraph", "text": "A *quick* <b>dinner</b>."},
                   {"type": "list", "ordered": False, "items": ["200 g spaghetti", "1 lemon"]},
                   {"type": "table", "header": ["Ingredient", "Weight"],
                    "rows": [["Spaghetti", "200 g"], ["Lemon"]]}],
        "tables": [], "links": [],
    }


class FakeApi:
    """Stands in for ui.client.Api: canned answers, and a record of every call made."""
    calls = []
    expired = False  # True: every call answers like an expired token

    def __init__(self, token):
        self.token = token

    def __getattribute__(self, name):
        if not name.startswith("_") and name not in ("token", "calls", "expired") \
                and type(self).expired:
            raise client.SessionExpired(401, "Invalid or expired token")
        return object.__getattribute__(self, name)

    def health(self):
        return {"database": "ok", "queue_length": 30, "running": 2, "dead": 3,
                "active_workers": 2}

    def sites(self):
        return ["life-and-lemons", "wikibooks"]

    def scrapes(self):
        return [SCRAPE]

    def scrape(self, scrape_id):
        return {**SCRAPE, "errors": [{"job_id": 3, "url": "https://example.com/bad",
                                      "status": "queued", "attempts": 2, "error": "HTTP 503",
                                      "finished_at": None}],
                "rejections": [{"page_id": 4, "url": "https://example.com/overview",
                                "reason": "recipe.ingredients: too short",
                                "fetched_at": "2026-12-03T12:03:00+00:00"}]}

    def workers(self):
        return [{"worker_id": "a1-7", "started_at": "2026-12-03T10:00:00+00:00",
                 "last_seen": "2026-12-03T12:04:00+00:00", "active": True, "jobs_done": 40}]

    def start_scrape(self, site, kind, max_pages=None):
        FakeApi.calls.append(("start_scrape", site, kind, max_pages))
        return {**SCRAPE, "id": 15, "site": site, "kind": kind, "max_pages": max_pages or 100}

    def dead_jobs(self):
        return {"total": 1, "jobs": [{"id": 54, "scrape_id": 5, "site": "wikibooks",
                                      "url": "https://no-such-host.invalid/recipe",
                                      "attempts": 5, "last_error": "Name or service not known",
                                      "finished_at": "2026-12-02T16:22:00+00:00"}]}

    def retry(self, job_id):
        FakeApi.calls.append(("retry", job_id))
        return {"id": job_id, "status": "queued"}

    def search(self, q, site=None, limit=10, offset=0):
        FakeApi.calls.append(("search", q, site, limit, offset))
        return {"total": 1, "results": [
            {"id": 7, "url": "https://example.com/lemon-pasta/", "site": "demo",
             "title": "Lemon Pasta", "version": 2, "removed_at": None, "rank": 0.5,
             "snippet": "Add the <mark>lemon</mark> &amp; *zest*."}]}

    def versions(self, page_id):
        return VERSIONS

    def document(self, page_id, version=None):
        FakeApi.calls.append(("document", page_id, version))
        return document(version or 2)

    def raw_page(self, page_id, scrape_id=None):
        return {"page_id": page_id, "url": "https://example.com/lemon-pasta/", "site": "demo",
                "removed_at": None, "fetch_id": 1, "scrape_id": scrape_id, "status_code": 200,
                "fetched_at": "2026-12-03T12:05:00+00:00", "rejected": None,
                "html": "<html><body><h1>Lemon Pasta</h1></body></html>"}


@pytest.fixture(autouse=True)
def fake_api(monkeypatch):
    FakeApi.calls, FakeApi.expired = [], False
    monkeypatch.setattr(client, "Api", FakeApi)
    monkeypatch.setattr(client, "login", fake_login)


def run(role=None, **state):
    """Run the app once, logged in as `role` (or not logged in), with extra session state."""
    at = AppTest.from_file(APP, default_timeout=30)
    if role:
        at.session_state["token"] = token_for(role)
        at.session_state["user"] = role
        at.session_state["role"] = role
    for key, value in state.items():
        at.session_state[key] = value
    return at.run()


def labelled(widgets, label):
    return next(w for w in widgets if w.label == label)


def texts(elements):
    return [e.value for e in elements]


# --- login ---

def test_login_offers_both_users_and_refuses_a_wrong_password():
    at = run()
    user = labelled(at.selectbox, "User")
    assert user.options == ["viewer", "admin"]

    at.text_input[0].input("wrong")
    at.button[0].click().run()
    assert texts(at.error) == ["Wrong user name or password"]

    labelled(at.selectbox, "User").select("admin")
    at.text_input[0].input("pw")
    at.button[0].click().run()
    assert at.session_state["role"] == "admin"
    assert texts(at.header) == ["Dashboard"]


def test_an_expired_session_goes_back_to_the_login_screen():
    FakeApi.expired = True
    at = run("viewer")
    assert labelled(at.selectbox, "User").options == ["viewer", "admin"]
    assert texts(at.info) == ["Your session expired: log in again."]


# --- dashboard ---

def test_a_viewer_sees_progress_queue_workers_and_errors_but_no_admin_controls():
    at = run("viewer")
    assert [(m.label, m.value) for m in at.metric] == [
        ("Queue", "30"), ("Running", "2"), ("Dead", "3"), ("Active workers", "2")]
    scrapes = at.dataframe[0].value
    assert (scrapes["id"][0], scrapes["jobs"][0], scrapes["progress"][0]) == (14, "68/100", 0.68)
    errors, rejections = at.dataframe[1].value, at.dataframe[2].value
    assert errors["error"][0] == "HTTP 503"
    assert rejections["reason"][0] == "recipe.ingredients: too short"
    assert "Start a scrape" not in texts(at.subheader)
    assert "Dead-letter queue" not in texts(at.subheader)


def test_an_admin_starts_a_scrape_and_retries_a_dead_job():
    at = run("admin")
    labelled(at.selectbox, "Site").select("wikibooks")
    labelled(at.radio, "Kind").set_value("incremental")
    labelled(at.number_input, "Max pages (0: the site's own limit)").set_value(50)
    labelled(at.button, "Start").click().run()
    assert ("start_scrape", "wikibooks", "incremental", 50) in FakeApi.calls
    assert texts(at.success) == ["Scrape 15 started: wikibooks, incremental, up to 50 pages."]

    at.button(key="retry-54").click().run()
    assert ("retry", 54) in FakeApi.calls
    assert "Job 54 is queued again (attempts reset to 0)." in texts(at.success)


# --- search ---

def test_search_passes_the_site_filter_and_shows_highlighted_snippets():
    at = run("viewer", view="Search")
    at.text_input[0].input("lemon")
    labelled(at.selectbox, "Site").select("wikibooks")
    labelled(at.button, "Search").click().run()
    assert ("search", "lemon", "wikibooks", 10, 0) in FakeApi.calls
    # <mark> kept for the highlight; Markdown in the scraped text shown as written
    assert r"Add the <mark>lemon</mark> &amp; \*zest\*\." in texts(at.markdown)


def test_open_on_a_search_result_shows_that_document():
    at = run("viewer", view="Search", search={"q": "lemon", "site": None, "page": 0})
    at.button(key="open-7").click().run()
    assert at.session_state["view"] == "Document"
    assert texts(at.title) == ["Lemon Pasta"]


# --- document ---

def test_the_document_page_shows_the_standard_recipe_card_and_version_history():
    at = run("viewer", view="Document", doc_id=7)
    assert texts(at.title) == ["Lemon Pasta"]
    assert [(m.label, m.value) for m in at.metric] == [
        ("Serves", "4"), ("Prep", "—"), ("Cook", "15 min"), ("Total", "25 min")]
    shown = texts(at.markdown)
    assert r"**Category:** Main · **Tags:** pasta, quick" in shown  # no empty Cuisine
    assert "- 200 g spaghetti\n- 1 lemon" in shown
    assert r"1\. Boil the pasta\." not in shown  # numbers are Markdown's, not escaped text
    assert "1. Boil the pasta\\.\n2. Add the \\*lemon\\*\\." in shown
    assert "https://example.com/lemon-pasta/" in " ".join(shown)  # the source URL
    assert at.toggle(key="live").value is True  # live styles and images on by default

    history = at.dataframe[-1].value
    assert list(history["version"]) == [2, 1]
    assert list(history["scrape"]) == [15, 9]


def test_choosing_an_older_version_asks_the_api_for_it():
    at = run("viewer", view="Document", doc_id=7)
    labelled(at.selectbox, "Version").select(1).run()
    assert ("document", 7, 1) in FakeApi.calls
    assert "version 1" in " ".join(texts(at.markdown))


def test_cleaned_blocks_keep_tables_with_their_header():
    at = run("viewer", view="Document", doc_id=7)
    table = at.dataframe[0].value  # in Full cleaned page
    assert list(table.columns) == ["Ingredient", "Weight"]
    assert list(table["Weight"]) == ["200 g", ""]  # a short row is padded


# --- showing scraped content safely ---

def test_scraped_text_is_shown_as_plain_text():
    assert md("A *quick*  <b>dinner</b> # 1") == r"A \*quick\* &lt;b&gt;dinner&lt;/b&gt; \# 1"
    assert md_snippet("<mark>lemon</mark> &amp; _zest_") == r"<mark>lemon</mark> &amp; \_zest\_"


PAGE = """<html><head><meta http-equiv="refresh" content="0; url=https://evil.example/">
<script>alert(1)</script><link rel="stylesheet" href="/style.css"></head>
<body onload="steal()"><h1 onclick="steal()">Lemon Pasta</h1>
<a href="javascript:steal()">click</a><a href="/other/">other</a>
<iframe src="https://ads.example/"></iframe>
<img src="data:image/gif;base64,R0lGOD" data-lazy-src="/pasta.jpg" alt="pasta"></body></html>"""


def test_the_original_page_runs_no_scripts_and_loads_nothing_with_the_live_site_off():
    shown = original_page(PAGE, "https://example.com/lemon-pasta/", live=False)
    for gone in ("<script", "alert(1)", "onclick", "onload", "javascript:", "<iframe",
                 "refresh", "<base"):
        assert gone not in shown
    assert "default-src 'none'" in shown  # the browser may load nothing from outside
    assert "Lemon Pasta" in shown and 'href="/other/"' in shown  # the content stays


def test_the_original_page_with_the_live_site_on_loads_styles_and_images_from_it():
    shown = original_page(PAGE, "https://example.com/lemon-pasta/", live=True)
    assert '<base href="https://example.com/lemon-pasta/" target="_blank"/>' in shown
    assert "script-src 'none'" in shown and "<script" not in shown
    assert 'src="/pasta.jpg"' in shown  # the lazy-loaded image's real address
