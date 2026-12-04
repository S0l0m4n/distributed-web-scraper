"""Our own test site, for demos, the benchmark and Site B. Never a real site.

    uvicorn testserver.main:app --port 8080      (in Compose: http://testserver:8080,
                                                  and http://spa:8080 for Site B)

Four parts:
- Fault pages (/faults/...): misbehave on cue, so every failure the workers must survive
  can be shown: slow replies, timeouts, 429 with Retry-After, 503, a page that always fails.
- An editable recipe (/recipes/test-stew): POST .../edit changes it, so the next incremental
  scrape makes a new version.
- Benchmark pages (/bench/...): 12 list pages linking 600 numbered copies of two real
  Wikibooks pages, each reply delayed by BENCH_DELAY seconds (standing in for the network).
- Site B (/spa/...): TheMealDB recipes on pages drawn by JavaScript, for the browser fetcher.

State (fault counters, the edit) is kept in memory: a restart or POST /reset clears it.
Replies wait with asyncio.sleep, so one slow reply doesn't hold up the others.
"""
import asyncio
import json
import os
from collections import Counter
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import HTMLResponse, PlainTextResponse

app = FastAPI(title="Test server")

SLOW_SECONDS = 8  # /faults/slow: long enough to kill a worker mid-job, under its 10 s timeout
TIMEOUT_SECONDS = 15  # /faults/timeout: longer than the worker's 10 s timeout
TIMEOUTS_BEFORE_OK = 2
RETRY_AFTER = 5  # seconds, sent with the 429
BENCH_DELAY = float(os.environ.get("BENCH_DELAY", "0.3"))
BENCH_PAGES = 600
BENCH_PER_LIST = 50
BENCH_LISTS = BENCH_PAGES // BENCH_PER_LIST

# Real Wikibooks pages (CC BY-SA), the same files the tests use. Odd benchmark pages are
# copies of the first, even pages of the second.
FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
BENCH_SOURCES = [("wikibooks_guacamole.html", "Guacamole I"),
                 ("wikibooks_banana_bread.html", "Banana Bread I")]

requests_seen = Counter()  # fault page -> how many requests it has had
state = {"stew_edited": False}


async def pause(seconds):
    """Wait without blocking other requests. Tests replace this to record waits instead."""
    await asyncio.sleep(seconds)


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    return "User-agent: *\nAllow: /\n"


@app.post("/reset")
def reset():
    """Fault counters back to zero and the edit undone, to run a demo again."""
    requests_seen.clear()
    state["stew_edited"] = False
    return {"reset": True}


# --- small recipe pages ---

def recipe_page(name, ingredients, cook_min, text):
    """A recipe page with schema.org recipe data (JSON-LD), as a real recipe site has."""
    data = {"@context": "https://schema.org", "@type": "Recipe", "name": name,
            "recipeIngredient": ingredients, "cookTime": f"PT{cook_min}M",
            "recipeInstructions": [{"@type": "HowToStep", "text": text}]}
    items = "".join(f"<li>{i}</li>" for i in ingredients)
    return HTMLResponse(
        f"<html><head><title>{name}</title>"
        f'<script type="application/ld+json">{json.dumps(data)}</script></head>'
        f"<body><h1>{name}</h1><h2>Ingredients</h2><ul>{items}</ul>"
        f"<h2>Method</h2><p>{text}</p></body></html>")


def fault_recipe(name):
    """The same page every time, so re-scrapes don't make new versions of fault pages."""
    return recipe_page(f"Fault page: {name}", ["1 cup patience", "2 retries"], 10,
                       "Keep trying: this page answers in the end.")


# --- fault pages ---

FAULTS = {
    "slow": f"answers after {SLOW_SECONDS} s: kill the worker meanwhile",
    "timeout": f"first {TIMEOUTS_BEFORE_OK} requests take {TIMEOUT_SECONDS} s, then answers",
    "429": f"first request: 429 with Retry-After: {RETRY_AFTER}, then answers",
    "503": "first request: 503, then answers",
    "500": "always 500",
}


@app.get("/faults/", response_class=HTMLResponse)
def faults_index():
    links = "".join(f'<li><a href="/faults/{name}">{name}</a>: {what}</li>'
                    for name, what in FAULTS.items())
    return (f"<html><body><h1>Fault pages</h1><ul>{links}</ul>"
            '<p><a href="/recipes/test-stew">Test stew</a>: an editable recipe</p>'
            "</body></html>")


@app.get("/faults/{name}")
async def fault(name: str):
    if name not in FAULTS:
        raise HTTPException(404)
    requests_seen[name] += 1
    n = requests_seen[name]
    if name == "slow":
        await pause(SLOW_SECONDS)
    elif name == "timeout" and n <= TIMEOUTS_BEFORE_OK:
        await pause(TIMEOUT_SECONDS)  # the worker gives up first
    elif name == "429" and n == 1:
        return Response("Too many requests", 429, {"Retry-After": str(RETRY_AFTER)})
    elif name == "503" and n == 1:
        return Response("Service unavailable", 503)
    elif name == "500":
        return Response("Internal server error", 500)
    return fault_recipe(name)


# --- the editable recipe ---

@app.get("/recipes/test-stew")
def test_stew():
    if state["stew_edited"]:
        return recipe_page("Test stew", ["500 g lamb", "2 onions", "1 l stock"], 45,
                           "Simmer everything for 45 minutes.")
    return recipe_page("Test stew", ["500 g beef", "2 onions", "1 l stock"], 60,
                       "Simmer everything for an hour.")


@app.post("/recipes/test-stew/edit")
def edit_test_stew():
    """Change the page (lamb instead of beef, 45 min instead of 60) until the next reset."""
    state["stew_edited"] = True
    return {"edited": True}


# --- benchmark pages ---

@app.get("/bench/list/{n}", response_class=HTMLResponse)
async def bench_list(n: int):
    if not 1 <= n <= BENCH_LISTS:
        raise HTTPException(404)
    await pause(BENCH_DELAY)
    first = (n - 1) * BENCH_PER_LIST + 1
    links = "".join(f'<li><a href="/bench/recipe/{i}">Benchmark recipe {i}</a></li>'
                    for i in range(first, first + BENCH_PER_LIST))
    following = f'<a href="/bench/list/{n + 1}">next page</a>' if n < BENCH_LISTS else ""
    return f"<html><body><h1>Benchmark list {n}</h1><ul>{links}</ul>{following}</body></html>"


@app.get("/bench/recipe/{n}", response_class=HTMLResponse)
async def bench_recipe(n: int):
    if not 1 <= n <= BENCH_PAGES:
        raise HTTPException(404)
    await pause(BENCH_DELAY)
    return bench_copy(n)


def bench_copy(n):
    """A real page, renamed "Benchmark n: ..." wherever its name is shown (the <title>,
    the page heading), so each of the 600 is a distinct document with its own hash."""
    filename, name = BENCH_SOURCES[(n - 1) % len(BENCH_SOURCES)]
    old = f"Cookbook:{name}"
    new = f"Cookbook:Benchmark {n}: {name}"
    return (source_html(filename).replace(f"<title>{old} ", f"<title>{new} ")
            .replace(f">{old}<", f">{new}<"))


_sources = {}


def source_html(filename):
    if filename not in _sources:
        _sources[filename] = (FIXTURES / filename).read_text(encoding="utf-8")
    return _sources[filename]


# --- Site B: a recipe site drawn by JavaScript (single-page app) ---
#
# /spa/ and /spa/recipe/{id} send an empty <div id="app"> and a script. The script asks
# /spa/api/... for the data as JSON and draws the page in the browser, so a plain HTTP
# client sees no recipe and no links: only a browser can scrape it. The recipes come from
# TheMealDB (testserver/mealdb.json, saved by testserver/fetch_mealdb.py).

MEALS_FILE = Path(__file__).resolve().parent / "mealdb.json"
_meals = {}


def meals():
    """{id: recipe} from mealdb.json, read once."""
    if not _meals:
        for m in json.loads(MEALS_FILE.read_text(encoding="utf-8")):
            _meals[m["id"]] = m
    return _meals


# Builds the page with createElement and textContent only, never innerHTML, so text from
# the data can't inject markup.
SPA_SCRIPT = """
const app = document.getElementById("app");
function add(parent, tag, text) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  parent.appendChild(el);
  return el;
}
async function draw() {
  const m = location.pathname.match(/^\\/spa\\/recipe\\/(\\d+)$/);
  if (!m) {
    const list = await (await fetch("/spa/api/recipes")).json();
    document.title = "Recipes";
    add(app, "h1", "Recipes");
    const ul = add(app, "ul");
    for (const r of list) {
      const a = add(add(ul, "li"), "a", r.name);
      a.href = "/spa/recipe/" + r.id;
    }
  } else {
    const r = await (await fetch("/spa/api/recipe/" + m[1])).json();
    document.title = r.name;
    add(app, "h1", r.name);
    add(app, "p", r.category + " · " + r.area);
    const img = add(app, "img");
    img.src = r.image;
    img.alt = r.name;
    add(app, "h2", "Ingredients");
    const ul = add(app, "ul");
    for (const i of r.ingredients) add(ul, "li", i);
    add(app, "h2", "Method");
    const ol = add(app, "ol");
    for (const s of r.steps) add(ol, "li", s);
  }
}
draw();
"""


def spa_shell():
    return HTMLResponse('<html><head><title>Loading</title></head><body><div id="app"></div>'
                        f"<script>{SPA_SCRIPT}</script></body></html>")


@app.get("/spa/", response_class=HTMLResponse)
def spa_index():
    return spa_shell()


@app.get("/spa/recipe/{n}", response_class=HTMLResponse)
def spa_recipe(n: int):
    if n not in meals():
        raise HTTPException(404)
    return spa_shell()


@app.get("/spa/api/recipes")
def spa_api_recipes():
    return [{"id": m["id"], "name": m["name"]} for m in meals().values()]


@app.get("/spa/api/recipe/{n}")
def spa_api_recipe(n: int):
    if n not in meals():
        raise HTTPException(404)
    return meals()[n]
