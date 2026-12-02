# Repo layout

Every committed file and directory, one line each. Updated at step 6a-2 (1 Dec 2026).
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
│   ├── queue.py            # claim() and finish() with 30 s leases; LostJob when another worker has taken the job over
│   ├── start.py            # `python -m scraper.start <site> [--max-pages N]`: creates a scrape and queues its start URLs
│   ├── urls.py             # normalize(): one spelling per URL, plus the Wikibooks pagination-link rewrite
│   └── worker.py           # the worker loop: claim, fetch with requests, save page + finish job in one transaction
├── tests/                  # pytest; database tests use recipes_test, wiped before every test
│   ├── conftest.py         # fixtures: conn (empty test database), conn2 (a second "worker" connection)
│   ├── test_queue.py       # claiming, lease expiry and reclaim, finishing only while owner, page upsert
│   ├── test_start.py       # starting a scrape: scrape row, start jobs, max_pages override
│   └── test_urls.py        # URL normalization rules
├── .dockerignore           # keeps .env, .venv, .git and caches out of the image
├── .env.example            # template for .env: Postgres user, password, database, host, port
├── .gitignore              # .env, .venv/, __pycache__/, docs/*.pdf, docs/day_plan.md, .vscode/
├── CLAUDE.md               # working rules and context for Claude Code
├── Dockerfile              # worker image: python:3.12-slim + requirements.txt + scraper/
├── README.md               # quick start and how to run the tests
├── docker-compose.yml      # services: db (postgres:16, data in volume pgdata) and worker (scaled with --scale)
├── pyproject.toml          # pytest and ruff settings
├── requirements-dev.txt    # pytest, ruff (development and CI only)
├── requirements.txt        # requests, psycopg, python-dotenv, PyYAML (installed in the image)
└── sites.yaml              # per site: start URLs, max_pages, max_depth (Wikibooks, Life & Lemons)
```

Local only, not committed: `.env` (real settings), `.venv/` (Python environment), `docs/day_plan.md` (day plan), `docs/*.pdf` (the brief).
