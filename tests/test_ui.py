"""Tests for the web UI (ui/). Streamlit's AppTest runs the app script without a browser:
a test fills in fields, clicks buttons, then checks what's on the page. The API is
replaced by FakeApi below, so no server or database is needed."""
import base64
import json

import pytest
from streamlit.testing.v1 import AppTest

from ui import client, login
from ui.safe import md, md_snippet, original_page, resizer_hash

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
                   "dead": 3}, "error_count": 4, "rejection_count": 1}
CLEAN_SCRAPE = {**SCRAPE, "id": 13, "finished": True, "finished_at": "2026-12-03T11:00:00+00:00",
                "error_count": 0, "rejection_count": 0,
                "jobs": {"queued": 0, "running": 0, "done": 10, "skipped": 0, "removed": 0,
                         "dead": 0}}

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
        "scrape_id": VERSIONS[version - 1]["scrape_id"], "doc_type": "recipe",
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
    document_total = 12  # documents the list reports, for the page buttons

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
        return [SCRAPE, CLEAN_SCRAPE]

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

    def documents(self, site=None, page=1, page_size=10):
        FakeApi.calls.append(("documents", site, page, page_size))
        return {"total": FakeApi.document_total, "page": page, "page_size": page_size,
                "documents": [
            {"id": 7, "url": "https://example.com/lemon-pasta/", "site": "demo",
             "title": "Lemon Pasta", "version": 2, "content_hash": "3fa2" * 16,
             "scraped_at": "2026-12-03T12:05:00+00:00", "removed_at": None}]}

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

    ask_reply = {  # what ask() answers; a test may set an exception instead
        "answer": "The total time is 25 minutes. [1]", "refused": False,
        "citations": [{"n": 1, "url": "https://example.com/lemon-pasta/", "page_id": 7,
                       "heading_path": "Lemon Pasta > Details", "quote": "Total time: 25 min"}],
        "retrieved_urls": ["https://example.com/lemon-pasta/", "https://example.com/soup/"]}

    def ask(self, question, site=None, mode="rag"):
        FakeApi.calls.append(("ask", question, site, mode))
        if isinstance(FakeApi.ask_reply, Exception):
            raise FakeApi.ask_reply
        return FakeApi.ask_reply

    def graph_nodes(self, q):
        FakeApi.calls.append(("graph_nodes", q))
        return [{"id": 5, "type": "Recipe", "name": "Teriyaki Sauce", "site": "wikibooks",
                 "url": "https://example.com/teriyaki/", "edges": 32},
                {"id": 6, "type": "Ingredient", "name": "teriyaki glaze", "site": None,
                 "url": None, "edges": 1}]

    def graph_neighbors(self, node_id, limit=None):
        FakeApi.calls.append(("graph_neighbors", node_id))
        return {"total": 1, "nodes": [
            {"id": 6, "type": "Ingredient", "name": "teriyaki glaze", "site": None, "url": None,
             "hop": 0},
            {"id": 8, "type": "Recipe", "name": "Scallops", "site": "wikibooks", "url": None,
             "hop": 1}], "edges": [
            {"id": 1, "type": "USES", "from": 8, "to": 6, "amount": "1 cup", "evidence": [
                {"url": "https://example.com/scallops/", "page_id": 7,
                 "span": "1 cup teriyaki glaze"}]}]}

    def raw_page(self, page_id, scrape_id=None):
        FakeApi.calls.append(("raw_page", page_id, scrape_id))
        return {"page_id": page_id, "url": "https://example.com/lemon-pasta/", "site": "demo",
                "removed_at": None, "fetch_id": 1, "scrape_id": scrape_id, "status_code": 200,
                "fetched_at": "2026-12-03T12:05:00+00:00", "rejected": None,
                "html": "<html><body><h1>Lemon Pasta</h1></body></html>"}


@pytest.fixture(autouse=True)
def fake_api(monkeypatch):
    FakeApi.calls, FakeApi.expired, FakeApi.document_total = [], False, 12
    monkeypatch.setattr(client, "Api", FakeApi)
    monkeypatch.setattr(client, "login", fake_login)
    monkeypatch.setattr(login, "saved_token", lambda: None)  # no cookie, unless a test sets one


def run(role=None, view=None, **query):
    """Run the app logged in as `role` (or not logged in), on `view` (a view file such as
    "search.py"; default: the dashboard), with these query parameters in the URL."""
    at = AppTest.from_file(APP, default_timeout=30)
    if role:
        at.session_state["token"] = token_for(role)
        at.session_state["user"] = role
        at.session_state["role"] = role
    at.query_params.update(query)
    at.run()
    if view:
        at.switch_page(view).run()
    return at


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


def cookie_scripts(at):
    return [e.proto.body for e in at.get("html")]


def test_a_refresh_logs_in_from_the_cookie_and_log_out_deletes_it(monkeypatch):
    token = token_for("admin")
    monkeypatch.setattr(login, "saved_token", lambda: token)  # a refreshed tab
    at = run()
    assert at.session_state["role"] == "admin"
    assert texts(at.header) == ["Dashboard"]
    assert f"recipe_token={token}; max-age=" in cookie_scripts(at)[0]  # kept while logged in

    labelled(at.button, "Log out").click().run()
    assert "token" not in at.session_state  # the cookie read at the start doesn't count now
    assert "recipe_token=; max-age=0" in cookie_scripts(at)[0]  # deleted from the browser


def test_an_expired_or_broken_cookie_is_ignored(monkeypatch):
    expired = base64.urlsafe_b64encode(json.dumps(
        {"sub": "admin", "role": "admin", "exp": 1}).encode()).decode().rstrip("=")
    for cookie in (f"e30.{expired}.sig", "not a token"):
        monkeypatch.setattr(login, "saved_token", lambda: cookie)
        at = run()
        assert not at.exception
        assert "token" not in at.session_state
        assert labelled(at.selectbox, "User")  # the login screen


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
    assert list(scrapes["errors"]) == [4, 0]
    # Only scrapes with errors or rejected documents can be picked
    assert labelled(at.selectbox, "Scrape").options == ["14 · wikibooks"]
    errors, rejections, workers = (d.value for d in at.dataframe[1:4])
    assert errors["error"][0] == "HTTP 503"
    assert rejections["reason"][0] == "recipe.ingredients: too short"
    assert list(workers["worker"]) == ["a1-7"]
    assert not at.expander  # nothing folded away
    assert "Start a scrape" not in texts(at.subheader)
    assert "Dead-letter queue" not in texts(at.subheader)


def test_the_loading_cover_is_gone_once_the_dashboard_is_drawn():
    at = run("viewer")
    assert texts(at.header) == ["Dashboard"]
    assert not [m for m in texts(at.markdown) if "position: fixed" in m]


def test_an_admin_sees_start_a_scrape_above_the_recent_scrapes():
    subheaders = texts(run("admin").subheader)
    assert subheaders.index("Start a scrape") < subheaders.index("Recent scrapes")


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
    at = run("viewer", view="search.py")
    at.text_input[0].input("lemon")
    labelled(at.selectbox, "Site").select("wikibooks")
    labelled(at.button, "Search").click().run()
    assert ("search", "lemon", "wikibooks", 10, 0) in FakeApi.calls
    assert (at.query_params["q"], at.query_params["site"]) == ("lemon", "wikibooks")  # in the URL
    # <mark> kept for the highlight; Markdown in the scraped text shown as written
    assert r"Add the <mark>lemon</mark> &amp; \*zest\*\." in texts(at.markdown)


def test_a_second_search_uses_the_new_words_and_site():
    at = run("viewer", view="search.py")
    at.text_input[0].input("lemon")
    labelled(at.button, "Search").click().run()
    at.text_input[0].input("pasta")
    labelled(at.selectbox, "Site").select("wikibooks")
    labelled(at.button, "Search").click().run()
    assert FakeApi.calls[-1] == ("search", "pasta", "wikibooks", 10, 0)
    assert (at.query_params["q"], at.query_params["site"]) == ("pasta", "wikibooks")
    assert at.text_input[0].value == "pasta"


def test_a_search_in_the_url_is_run_again_on_the_page_of_results_asked_for():
    run("viewer", view="search.py", q="lemon", site="demo", page="2")  # as after Back
    assert ("search", "lemon", "demo", 10, 10) in FakeApi.calls


def test_page_buttons_show_first_last_and_ten_around_the_current_page():
    FakeApi.document_total = 200  # 20 pages
    at = run("viewer", view="search.py", page="10")
    numbers = [b for b in at.button if b.label.isdigit()]
    assert [b.label for b in numbers] == ["1", *map(str, range(6, 16)), "20"]
    assert [b.label for b in numbers if b.disabled] == ["10"]
    labelled(at.button, "20").click().run()
    assert at.query_params["page"] == "20"
    assert ("documents", None, 20, 10) in FakeApi.calls


# --- document ---

def test_the_document_page_shows_the_standard_recipe_card_and_version_history():
    at = run("viewer", view="document.py", id="7")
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
    assert [t.label for t in at.tabs] == ["Summary", "Full cleaned page", "Original page",
                                          "HTML source"]

    history = at.dataframe[-1].value
    assert list(history["version"]) == [2, 1]
    assert list(history["scrape"]) == [15, 9]


def test_choosing_an_older_version_asks_the_api_for_it():
    at = run("viewer", view="document.py", id="7")
    labelled(at.selectbox, "Version").select(1).run()
    assert at.query_params["version"] == "1"  # in the URL: Back returns to version 2
    assert ("document", 7, 1) in FakeApi.calls
    assert "version 1" in " ".join(texts(at.markdown))


def test_only_the_open_tab_is_drawn():
    at = run("viewer", view="document.py", id="7")
    assert at.metric and not at.get("iframe")  # Summary open; the original page isn't loaded
    assert not any(c[0] == "raw_page" for c in FakeApi.calls)
    at.session_state["tab"] = "Original page"
    at.run()
    assert at.get("iframe") and not at.metric
    assert ("raw_page", 7, 15) in FakeApi.calls


def test_cleaned_blocks_keep_tables_with_their_header():
    at = run("viewer", view="document.py", id="7")
    at.session_state["tab"] = "Full cleaned page"
    at.run()
    table = at.dataframe[0].value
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
                 "refresh"):
        assert gone not in shown
    assert "default-src 'none'" in shown  # the browser may load nothing from outside
    assert '<base href="https://example.com/lemon-pasta/"' in shown  # links go to the site
    assert "Lemon Pasta" in shown and 'href="/other/"' in shown  # the content stays


def test_the_original_page_with_the_live_site_on_loads_styles_and_images_from_it():
    shown = original_page(PAGE, "https://example.com/lemon-pasta/", live=True)
    assert '<base href="https://example.com/lemon-pasta/" target="_blank"/>' in shown
    assert "<script" not in shown
    assert 'src="/pasta.jpg"' in shown  # the lazy-loaded image's real address


def test_only_streamlits_height_report_may_run_in_the_original_page():
    # Found in the installed Streamlit: without it the frame can't grow to the page's height.
    assert resizer_hash().startswith("'sha256-")
    for live in (True, False):
        shown = original_page(PAGE, "https://example.com/lemon-pasta/", live)
        assert f"script-src {resizer_hash()}" in shown


# --- ask ---

def ask(at, question, site=None):
    at.text_area[0].input(question)
    if site:
        labelled(at.selectbox, "Site").select(site)
    labelled(at.button, "Ask").click().run()


def asked():
    return [c for c in FakeApi.calls if c[0] == "ask"]


def test_ask_sends_the_question_and_site_and_shows_the_answer_with_its_citations():
    at = run("viewer", view="ask.py")
    ask(at, "What is the total time?", "wikibooks")
    assert asked() == [("ask", "What is the total time?", "wikibooks", "rag")]
    assert (at.query_params["q"], at.query_params["site"]) == (
        "What is the total time?", "wikibooks")  # in the URL
    shown = texts(at.markdown)
    assert any("The total time is 25 minutes" in m and "[1]" in m for m in shown)
    assert "> Total time: 25 min" in shown
    assert any("https://example.com/lemon-pasta/" in c for c in texts(at.caption))  # the source
    [open_link] = [link for link in at.get("page_link") if link.proto.label == "Open"]
    assert open_link.proto.page == "document"
    assert open_link.proto.query_string == "id=7&from=ask"  # back to the answer from there


def test_graphrag_asks_in_graph_mode_and_keeps_the_mode_in_the_url():
    at = run("viewer", view="ask.py")
    at.text_area[0].input("Which chili is meant?")
    labelled(at.radio, "Mode").set_value("GraphRAG")
    labelled(at.button, "Ask").click().run()
    assert asked() == [("ask", "Which chili is meant?", None, "graph")]
    assert at.query_params["mode"] == "graph"


def test_a_refusal_is_shown_as_an_info_box(monkeypatch):
    monkeypatch.setattr(FakeApi, "ask_reply", {
        "answer": "The scraped pages don't answer this.", "refused": True, "citations": [],
        "retrieved_urls": []})
    at = run("viewer", view="ask.py")
    ask(at, "How many calories?")
    assert texts(at.info) == [r"The scraped pages don't answer this\."]


def test_a_rerun_shows_the_kept_answer_without_asking_again():
    at = run("viewer", view="ask.py")
    ask(at, "What is the total time?")
    at.run()  # what any click on the page does, e.g. opening "Searched pages"
    at.run()
    assert len(asked()) == 1
    assert any("The total time is 25 minutes" in m and "[1]" in m for m in texts(at.markdown))


def test_no_answer_in_time_says_what_to_check(monkeypatch):
    monkeypatch.setattr(FakeApi, "ask_reply",
                        client.ApiError(504, "answer job 12 not done after 60 s"))
    at = run("viewer", view="ask.py")
    ask(at, "What is the total time?")
    [error] = texts(at.error)
    assert error.startswith("No answer within a minute: are the workers running?")
    assert "answer job 12 not done after 60 s" in error


# --- graph ---

def test_choosing_a_match_opens_that_nodes_neighbours_and_puts_it_in_the_url():
    at = run("viewer", view="graph.py")
    at.text_input[0].input("teriyaki")
    labelled(at.button, "Find").click().run()
    assert ("graph_nodes", "teriyaki") in FakeApi.calls
    labelled(at.button, "teriyaki glaze").click().run()
    at.run()  # what a click on an edge does: the neighbours are kept, not asked for again
    assert not at.exception
    assert [c for c in FakeApi.calls if c[0] == "graph_neighbors"] == [("graph_neighbors", 6)]
    assert at.query_params["id"] == "6"
    assert texts(at.subheader) == ["teriyaki glaze"]
