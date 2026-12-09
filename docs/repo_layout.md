# Repo layout

Every committed file and directory, one line each.
When a step adds, moves or removes a file, update this list in the same commit.

```
distributed-web-scraper/
├── .github/
│   └── workflows/
│       └── ci.yml          # CI on every push: ruff, pytest (with a Postgres service), worker, UI and autoscaler
│                           # image builds
├── api/                    # the web API (FastAPI): `uvicorn api.main:app`; Swagger at /docs
│   ├── __init__.py         # empty; marks api/ as a package
│   ├── auth.py             # bcrypt passwords, users from .env, JWT login tokens, admin/viewer role checks
│   └── main.py             # endpoints: login, health, workers, sites, scrapes, raw pages, documents and versions,
│                           # full-text search with highlighted snippets, dead-letter queue
├── autoscaler/             # optional container (Compose profile autoscale): as many workers as the queue needs
│   ├── Dockerfile          # its own image: python:3.12-slim + autoscaler/requirements.txt + scraper/db.py
│   ├── __init__.py         # empty; marks autoscaler/ as a package
│   ├── main.py             # every 5 s: queue length to workers needed; starts or stops worker containers through
│   │                       # Docker's socket, between 1 and the number --scale created
│   └── requirements.txt    # docker (Docker's Python library), psycopg, python-dotenv
├── bench/                  # the scaling benchmark
│   ├── __init__.py         # empty; marks bench/ as a package
│   ├── chart.html          # open in a browser, choose results.csv: throughput and time charts, results table
│   ├── results.csv         # one row per benchmark run: workers, jobs, documents, seconds, pages per minute
│   └── run.py              # `python -m bench.run N`: the 612 benchmark pages with N one-off workers, from an
│                           # empty recipes_bench database; appends to results.csv
├── docs/
│   ├── compliance/         # what each site allows: robots.txt copies (tests read them) and terms
│   │   ├── life-and-lemons_robots_2026-12-02.txt
│   │   ├── terms.md        # each site's terms: quoted clauses and what we do about them
│   │   └── wikibooks_robots_2026-12-02.txt
│   ├── concept_sketch.md   # the design: where the build is heading and why
│   ├── phase2_plan.md      # plan of attack for Phase 2
│   ├── report_notes.md     # points for the Phase 1 report: things not built, and why
│   ├── report_notes_phase2.md  # points for the Phase 2 report
│   └── repo_layout.md      # this file
├── dump/                   # SQL database backup files
├── scraper/                # our Python package; run modules from the repo root with `python -m scraper.<module>`
│   ├── __init__.py         # empty; marks scraper/ as a package
│   ├── browser.py          # fetch_rendered(): a page drawn by JavaScript, loaded in headless Chromium (Playwright);
│   │                       # one browser per worker, other hosts' requests blocked
│   ├── clean.py            # clean(): page HTML to content blocks (heading, paragraph, list, table, image), clutter
│   │                       # removed; content_links(): (url, text) in page order
│   ├── config.py           # USER_AGENT for every request; load_sites() reads sites.yaml into a dict
│   ├── db.py               # connect() from .env settings; tables (pages, scrapes, jobs, domain_slots, fetches,
│   │                       # document_versions with search index, doc_tables, doc_links, users, workers) and the
│   │                       # current_versions view, created under a lock
│   ├── export.py           # `python -m scraper.export`: every document version, one JSON Lines file per site,
│   │                       # plus a README with counts and credits, into export/ (git-ignored)
│   ├── extract.py          # make_document(): clean + recipe fields (embedded JSON-LD, else the blocks) + validation;
│   │                       # ingredients and steps (method) sections; ISO and plain-text times to minutes
│   ├── links.py            # extract_links() from HTML; link_kind(): content, pagination or skip; is_document()
│   ├── queue.py            # claim() (30 s leases, per-host rate limit); finish() and retry() (LostJob if taken over;
│   │                       # dead after 5 attempts); queue_links() within limits, none in incremental scrapes;
│   │                       # requeue_dead() for the dead-letter queue
│   ├── retries.py          # outcome() of a status code (done/removed/retry/dead); retry_delay(): backoff, Retry-After
│   ├── schema.py           # Pydantic models: Document (with content_hash), Recipe, Link, the five block types
│   ├── robots.py           # allowed(url): robots.txt check, rules cached per host for 1 hour per worker
│   ├── start.py            # `python -m scraper.start <site> [--max-pages N] [--incremental]`: creates a scrape, queues
│   │                       # its start URLs (or every known page), sets the host's rate limit
│   ├── store.py            # save_fetch() (raw page per scrape; 404/410 marks the page removed, other codes active),
│   │                       # save_version() (new version only on a new content hash, with tables, links and plain
│   │                       # text for search), reject()
│   ├── urls.py             # normalize(): one spelling per URL, plus the Wikibooks pagination-link rewrite
│   └── worker.py           # the worker loop: claim, robots.txt check, fetch (plain or browser, per site), build
│                           # the document; then in one
│                           # transaction save fetch + version (or rejection), queue links, finish. Failures: retry or
│                           # dead. Heartbeat every 5 s in the workers table. SIGTERM: finish the job, then exit
├── specs/                  # Prompts for Claude to make substantial code changes (currently not tracked)
├── testserver/             # our own test site (Compose service testserver, port 8080), never a real site
│   ├── __init__.py         # empty; marks testserver/ as a package
│   ├── fetch_mealdb.py     # one-off download of 120 TheMealDB recipes into mealdb.json
│   ├── main.py             # fault pages (slow, timeout, 429, 503, 500), an editable recipe, 600 benchmark pages
│   │                       # (numbered copies of the two Wikibooks fixtures, BENCH_DELAY per reply); POST /reset;
│   │                       # Site B (/spa/): recipe pages drawn by JavaScript from a JSON API
│   └── mealdb.json         # 120 recipes from TheMealDB's free API (credited in the README)
├── tests/                  # pytest; database tests use recipes_test, tables built once per run, emptied per test
│   ├── conftest.py         # fixtures: conn (empty test database), conn2 (a second "worker" connection)
│   ├── fixtures/
│   │   ├── wikibooks_banana_bread.html      # Cookbook:Banana Bread I, unmodified: ingredients in a table (CC BY-SA)
│   │   ├── wikibooks_category_recipes.html  # Category:Recipes as saved on 1 Dec 2026 (CC BY-SA)
│   │   ├── wikibooks_flour.html             # Cookbook:Flour, unmodified: a reference page, not a recipe (CC BY-SA)
│   │   └── wikibooks_guacamole.html         # Cookbook:Guacamole I, unmodified (CC BY-SA)
│   ├── test_api.py         # every endpoint: login and roles, health, scrapes, documents, search, dead-letter queue
│   ├── test_autoscaler.py  # queue length, workers needed, up at once and down after 30 s, which containers start
│   │                       # and stop (stand-in containers, no Docker)
│   ├── test_browser.py     # headless Chromium on Site B: the list's links, a recipe page to a document (skipped
│   │                       # without Chromium)
│   ├── test_clean.py       # cleaning the saved Wikibooks recipe and small hand-written pages
│   ├── test_db.py          # table creation waits while another container holds the schema lock
│   ├── test_export.py      # a page with two versions is one line, oldest first; a site with no documents
│   ├── test_extract.py     # recipe fields from the saved Wikibooks recipe and hand-written pages (JSON-LD, tables),
│   │                       # steps (JSON-LD sections, method headings), rejection, content hash
│   ├── test_links.py       # link extraction and classification: Wikibooks (saved page), Life & Lemons; documents
│   ├── test_queue.py       # claiming, lease expiry and reclaim, finishing only while owner, retries and dead jobs,
│   │                       # per-host rate limit, queue_links limits, incremental scrapes
│   ├── test_retries.py     # status-code outcomes, backoff doubling and cap, Retry-After in seconds or as a date
│   ├── test_robots.py      # robots.txt rules of both sites, 1-hour cache, missing file, server error
│   ├── test_start.py       # starting a scrape: scrape row, start jobs, max_pages override, host request interval,
│   │                       # incremental scrape of known pages
│   ├── test_store.py       # fetch overwrite per scrape, version 1 with tables and links, no new version for the same
│   │                       # hash, version 2 keeps version 1, change back, rejection, removed pages, plain text
│   ├── test_testserver.py  # the test server in-process: faults on cue, reset, page edit, benchmark lists and
│   │                       # pages (valid, distinct documents), Site B shells and JSON, sites.yaml follows its links
│   ├── test_ui.py          # the UI with a fake API: login, roles on the dashboard, search, document page and
│   │                       # versions; scraped text and fetched pages shown safely
│   ├── test_urls.py        # URL normalization rules
│   └── test_worker.py      # the worker's heartbeat in the workers table
├── ui/                     # the web UI (Streamlit): `python -m streamlit run ui/app.py`; talks only to the API
│   ├── Dockerfile          # the UI's own image: python:3.12-slim + ui/requirements.txt + ui/
│   ├── __init__.py         # empty; marks ui/ as a package
│   ├── app.py              # entry point: pages and their URLs (back/forward work), login gate; no sidebar
│   ├── client.py           # every API call (requests); ApiError, SessionExpired (401); the role in a token
│   ├── dashboard.py        # live (every 5 s): queue, workers, scrape progress, errors and rejections;
│   │                       # admins: start a scrape, dead-letter queue with Retry; log out at the bottom
│   ├── document.py         # tabs: recipe summary, full cleaned page, original page (full height), HTML source;
│   │                       # versions; id and version in the URL
│   ├── fmt.py              # times in local time, minutes, safe Markdown links
│   ├── header.py           # each page's title, level with one large blue button: search (dashboard) or back
│   ├── login.py            # login screen (user dropdown), log out, expired token back to login; login cookie
│   ├── requirements.txt    # streamlit, requests, beautifulsoup4 (the UI image only)
│   ├── safe.py             # scraped text as plain Markdown; fetched pages without scripts (policy allows only
│   │                       # Streamlit's height script, by hash), live site on/off
│   └── search.py           # keywords, site filter, highlighted snippets, pages of 10; no words: all documents;
│                           # search in the URL; title and Open open the document, address opens the site
├── .dockerignore           # keeps .env, .venv, .git and caches out of the image
├── .env.example            # template for .env: Postgres settings, JWT_SECRET, ADMIN_PASSWORD, VIEWER_PASSWORD,
│                           # DOCKER_SOCKET (autoscaler with rootless Docker)
├── .gitignore              # .env, .venv/, __pycache__/, export/, other files to ignore
├── CLAUDE.md               # working rules and context for Claude Code
├── Dockerfile              # one image for workers, API and test server: python:3.12-slim + requirements +
│                           # headless Chromium + sites.yaml + code + the two fixture pages the benchmark copies
├── README.md               # quick start, how to run the tests, how to use the API and the UI
├── REPORT.md               # report deliverable: sites, architecture, data model, choices, failures, benchmark
├── docker-compose.yml      # services: db (postgres:16, volume pgdata), worker (scaled with --scale), api (port 8000),
│                           # testserver (port 8080; also host name spa for Site B), ui (port 8501),
│                           # autoscaler (optional: profile autoscale)
├── pyproject.toml          # pytest and ruff settings
├── requirements-dev.txt    # pytest, ruff, httpx, the UI's and autoscaler's packages (development and CI only)
├── requirements.txt        # requests, psycopg, python-dotenv, PyYAML, beautifulsoup4, lxml, pydantic, fastapi,
│                           # uvicorn, PyJWT, bcrypt, python-multipart, playwright (in the image)
└── sites.yaml              # per site: start URLs, limits, request interval, follow / pagination / exclude / documents
                            # URL patterns, content area and clutter selectors, title prefix, render; sites:
                            # wikibooks, life-and-lemons, and testfaults, bench and mealdb (Site B) on our test
                            # server
```

Local only, not committed: `.env` (real settings), `.venv/` (Python environment).
