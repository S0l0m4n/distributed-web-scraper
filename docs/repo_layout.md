# Repo layout

Every committed file and directory, one line each.
When a step adds, moves or removes a file, update this list in the same commit.

```
distributed-web-scraper/
├── .github/
│   └── workflows/
│       └── ci.yml          # CI on every push: ruff, pytest (with a Postgres service), worker image build
├── docs/
│   ├── compliance/         # what each site allows: robots.txt copies (tests read them) and terms
│   │   ├── life-and-lemons_robots_2026-12-02.txt
│   │   ├── terms.md        # each site's terms: quoted clauses and what we do about them
│   │   └── wikibooks_robots_2026-12-02.txt
│   ├── concept_sketch.md   # the design: where the build is heading and why
│   ├── report_notes.md     # points for the final report: things not built, and why
│   └── repo_layout.md      # this file
├── scraper/                # our Python package; run modules from the repo root with `python -m scraper.<module>`
│   ├── __init__.py         # empty; marks scraper/ as a package
│   ├── clean.py            # clean(): page HTML to content blocks (heading, paragraph, list, table, image), clutter
│   │                       # removed; content_links(): (url, text) in page order
│   ├── config.py           # USER_AGENT for every request; load_sites() reads sites.yaml into a dict
│   ├── db.py               # connect() from .env settings; table definitions (pages, scrapes, jobs, domain_slots,
│   │                       # fetches, document_versions, doc_tables, doc_links), created under a lock
│   ├── extract.py          # make_document(): clean + recipe fields (embedded JSON-LD, else the blocks) + validation;
│   │                       # ISO and plain-text times to minutes
│   ├── links.py            # extract_links() from HTML; link_kind(): content, pagination or skip; is_document()
│   ├── queue.py            # claim() (30 s leases, per-host rate limit); finish() and retry() (LostJob if taken over;
│   │                       # dead after 5 attempts); queue_links() within limits, none in incremental scrapes
│   ├── retries.py          # outcome() of a status code (done/removed/retry/dead); retry_delay(): backoff, Retry-After
│   ├── schema.py           # Pydantic models: Document (with content_hash), Recipe, Link, the five block types
│   ├── robots.py           # allowed(url): robots.txt check, rules cached per host for 1 hour per worker
│   ├── start.py            # `python -m scraper.start <site> [--max-pages N] [--incremental]`: creates a scrape, queues
│   │                       # its start URLs (or every known page), sets the host's rate limit
│   ├── store.py            # save_fetch() (raw page per scrape; 404/410 marks the page removed, other codes active),
│   │                       # save_version() (new version only on a new content hash, with tables and links), reject()
│   ├── urls.py             # normalize(): one spelling per URL, plus the Wikibooks pagination-link rewrite
│   └── worker.py           # the worker loop: claim, robots.txt check, fetch, build the document; then in one
│                           # transaction save fetch + version (or rejection), queue links, finish. Failures: retry/dead
├── tests/                  # pytest; database tests use recipes_test, wiped before every test
│   ├── conftest.py         # fixtures: conn (empty test database), conn2 (a second "worker" connection)
│   ├── fixtures/
│   │   ├── wikibooks_banana_bread.html      # Cookbook:Banana Bread I, unmodified: ingredients in a table (CC BY-SA)
│   │   ├── wikibooks_category_recipes.html  # Category:Recipes as saved on 1 Dec 2026 (CC BY-SA)
│   │   └── wikibooks_recipe.html            # Cookbook:Guacamole I, unmodified (CC BY-SA)
│   ├── test_clean.py       # cleaning the saved Wikibooks recipe and small hand-written pages
│   ├── test_db.py          # table creation waits while another container holds the schema lock
│   ├── test_extract.py     # recipe fields from the saved Wikibooks recipe and hand-written pages (JSON-LD, tables),
│   │                       # rejection, content hash
│   ├── test_links.py       # link extraction and classification: Wikibooks (saved page), Life & Lemons; documents
│   ├── test_queue.py       # claiming, lease expiry and reclaim, finishing only while owner, retries and dead jobs,
│   │                       # per-host rate limit, queue_links limits, incremental scrapes
│   ├── test_retries.py     # status-code outcomes, backoff doubling and cap, Retry-After in seconds or as a date
│   ├── test_robots.py      # robots.txt rules of both sites, 1-hour cache, missing file, server error
│   ├── test_start.py       # starting a scrape: scrape row, start jobs, max_pages override, host request interval,
│   │                       # incremental scrape of known pages
│   ├── test_store.py       # fetch overwrite per scrape, version 1 with tables and links, no new version for the same
│   │                       # hash, version 2 keeps version 1, change back, rejection, removed pages
│   └── test_urls.py        # URL normalization rules
├── .dockerignore           # keeps .env, .venv, .git and caches out of the image
├── .env.example            # template for .env: Postgres user, password, database, host, port
├── .gitignore              # .env, .venv/, __pycache__/, other files to ignore
├── CLAUDE.md               # working rules and context for Claude Code
├── Dockerfile              # worker image: python:3.12-slim + requirements.txt + sites.yaml + scraper/
├── README.md               # quick start and how to run the tests
├── docker-compose.yml      # services: db (postgres:16, data in volume pgdata) and worker (scaled with --scale)
├── pyproject.toml          # pytest and ruff settings
├── requirements-dev.txt    # pytest, ruff (development and CI only)
├── requirements.txt        # requests, psycopg, python-dotenv, PyYAML, beautifulsoup4, lxml, pydantic (in the image)
└── sites.yaml              # per site: start URLs, limits, request interval, follow / pagination / exclude / documents
                            # URL patterns, content area and clutter selectors
```

Local only, not committed: `.env` (real settings), `.venv/` (Python environment), `docs/day_plan.md` (day plan),
`docs/*.pdf` (the brief).
