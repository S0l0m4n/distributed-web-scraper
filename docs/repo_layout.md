# Repo layout

Every committed file and directory, one line each.
When a step adds, moves or removes a file, update this list in the same commit.

```
distributed-web-scraper/
├── .github/
│   └── workflows/
│       └── ci.yml          # CI on every push: ruff, pytest (with a Postgres service), worker image build
├── docs/
│   ├── concept_sketch.md   # the design: where the build is heading and why
│   └── repo_layout.md      # this file
├── scraper/                # our Python package; run modules from the repo root with `python -m scraper.<module>`
│   ├── __init__.py         # empty; marks scraper/ as a package
│   ├── config.py           # load_sites(): reads sites.yaml into a dict
│   ├── db.py               # connect() from .env settings, table definitions (pages, scrapes, jobs), save_page() upsert
│   ├── links.py            # extract_links() from HTML (BeautifulSoup + lxml); link_kind(): content, pagination or skip
│   ├── queue.py            # claim() and finish() with 30 s leases (LostJob if taken over); queue_links() within depth/page limits
│   ├── start.py            # `python -m scraper.start <site> [--max-pages N]`: creates a scrape and queues its start URLs
│   ├── urls.py             # normalize(): one spelling per URL, plus the Wikibooks pagination-link rewrite
│   └── worker.py           # the worker loop: claim, fetch, then save page + queue links + finish job in one transaction
├── tests/                  # pytest; database tests use recipes_test, wiped before every test
│   ├── conftest.py         # fixtures: conn (empty test database), conn2 (a second "worker" connection)
│   ├── fixtures/
│   │   └── wikibooks_category_recipes.html  # Category:Recipes as saved on 1 Dec 2026 (CC BY-SA)
│   ├── test_links.py       # link extraction and classification, incl. the saved Wikibooks page
│   ├── test_queue.py       # claiming, lease expiry and reclaim, finishing only while owner, page upsert, queue_links limits
│   ├── test_start.py       # starting a scrape: scrape row, start jobs, max_pages override
│   └── test_urls.py        # URL normalization rules
├── .dockerignore           # keeps .env, .venv, .git and caches out of the image
├── .env.example            # template for .env: Postgres user, password, database, host, port
├── .gitignore              # .env, .venv/, __pycache__/, docs/*.pdf, docs/day_plan.md, .vscode/
├── CLAUDE.md               # working rules and context for Claude Code
├── Dockerfile              # worker image: python:3.12-slim + requirements.txt + sites.yaml + scraper/
├── README.md               # quick start and how to run the tests
├── docker-compose.yml      # services: db (postgres:16, data in volume pgdata) and worker (scaled with --scale)
├── pyproject.toml          # pytest and ruff settings
├── requirements-dev.txt    # pytest, ruff (development and CI only)
├── requirements.txt        # requests, psycopg, python-dotenv, PyYAML, beautifulsoup4, lxml (installed in the image)
└── sites.yaml              # per site: start URLs, limits, follow / pagination / exclude URL patterns
```

Local only, not committed: `.env` (real settings), `.venv/` (Python environment), `docs/day_plan.md` (day plan), `docs/*.pdf` (the brief).
