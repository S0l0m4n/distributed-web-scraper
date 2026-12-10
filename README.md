README
======
Phase 2: Track 1 (GraphRAG)
---------------------------
This project takes **Track 1** of Part C: an LLM extracts entities and relationships from the recipes into a knowledge graph, which answers questions alongside retrieval (RAG). Everything is stored in the same Postgres database: vectors through the pgvector extension, the graph in plain tables. Model calls run as queued jobs on the workers.

Models: Voyage `voyage-4` for embeddings, Anthropic Claude Haiku 5.5 for answers and extraction. Set `VOYAGE_API_KEY` and `ANTHROPIC_API_KEY` in `.env` (see `.env.example`).

Quick start
-----------
```
cd <repo-dir>
cp .env.example .env                                  # then set your own password
python3 -m venv .venv && source .venv/bin/activate    # private Python env for this project
pip install -r requirements.txt -r requirements-dev.txt

docker compose up -d --build --scale worker=2         # Postgres + 2 workers
docker compose logs -f worker                         # watch the workers
```

Tests
-----
The tests use a separate database, `recipes_test`, and wipe it on every run.
Create it once (use your own user name from `.env`):
```
docker compose exec db psql -U pancakes -d recipes -c "CREATE DATABASE recipes_test;"
```
Then, from the repo root:
```
ruff check .      # lint
pytest -v         # unit tests
```
CI (GitHub Actions) runs the same two commands, then builds the worker, UI and autoscaler images,
on every push.

API
---
The `api` container serves the web API on port 8000. Set `JWT_SECRET`, `ADMIN_PASSWORD` and
`VIEWER_PASSWORD` in `.env` first (see `.env.example`), then:
```
docker compose up -d --build --scale worker=2         # db, 2 workers, the api and the ui
```
- Interactive documentation: http://localhost:8000/docs. Click **Authorize**, log in as `admin`
  or `viewer`, then try any endpoint.
- `GET /health` needs no login. Everything else needs a token; admin-only: `POST /scrapes`,
  `GET /dlq`, `POST /dlq/{id}/retry`.

From the command line:
```
TOKEN=$(curl -s -X POST localhost:8000/auth/login -d "username=viewer&password=<VIEWER_PASSWORD>" \
        | python -c 'import sys, json; print(json.load(sys.stdin)["access_token"])')
curl -s -H "Authorization: Bearer $TOKEN" "localhost:8000/search?q=lemon+pasta"
```

Web UI
------
The `ui` container serves the web UI at http://localhost:8501 (started by the same
`docker compose up` command). Log in as `admin` or `viewer` with the passwords from `.env`.
- **Dashboard:** Queue, running and dead jobs, active workers, recent scrapes with progress (a
  🔵 in the finished column while one is running), the errors and rejected documents of scrapes
  that have any, and the workers, updating every 5 s.
  Admins also get **Start a scrape** and the **Dead-letter queue** with a Retry button per job.
- **Search:** Keywords with an optional site filter; with no words, every document is listed
  (by title, then site). A result's title and its Open button open the document; its address
  opens the page on the site. Title matches rank highest, then ingredients and method, then
  the rest of the page.
- **Document:** Tabs for the recipe in one standard layout for every site, the full cleaned
  page, the original page as fetched (scripts removed; styles and images from the live site
  unless you switch that off), and its HTML source; then the version history.

Pages, searches, documents and versions are in the URL, so the browser's back and forward
buttons work. The login is kept in a browser cookie until the token expires, so reloading
the tab keeps you logged in; Log out deletes it.

The UI only talks to the API. To run it from the laptop instead (with the API on port 8000):
```
python -m streamlit run ui/app.py
```

Test server
-----------
The `testserver` container is our own small site for the failure demos, the versioning demo
and the scaling benchmark, so none of them touch a real site. Workers reach it at
`http://testserver:8080`; from the laptop it's http://localhost:8080/faults/. It keeps its
state in memory; `curl -X POST localhost:8080/reset` starts the demos afresh.

| Page | Behaviour | Expected in the failure demo |
|---|---|---|
| `/faults/slow` | answers after 8 s (the worker's timeout is 10 s) | done on attempt 1; taken over by another worker if you kill its worker |
| `/faults/timeout` | the first 2 requests take 15 s (the worker times out), then it answers | done on attempt 3 |
| `/faults/429` | the first request gets 429 with `Retry-After: 5`, then it answers | done on attempt 2; the whole host waits 5 s |
| `/faults/503` | the first request gets 503, then it answers | done on attempt 2 |
| `/faults/500` | always 500 | dead after 5 attempts, in the dead-letter queue |
| `/recipes/test-stew` | a recipe; `POST /recipes/test-stew/edit` changes it (cook 60 → 45 min) | done, version 1 (version 2 after the versioning demo) |
| `/bench/list/1` … `12` | the benchmark: 600 numbered copies of two real Wikibooks pages, 0.3 s per reply | not part of the demo (see Benchmark) |

Two sites in `sites.yaml` use it: `testfaults` (the fault pages and the test stew) and `bench`.
They share the test server's rate limit, so don't run scrapes of both at the same time. Their stored
addresses say `testserver:8080`, which only the containers can open.

**Failure demos:** Start a scrape of the fault pages and watch the workers. Each page's expected
outcome is in the table's last column; the dashboard shows the dead job in its dead-letter queue.
```
curl -X POST localhost:8080/reset
python -m scraper.start testfaults
docker compose logs -f worker
```
To kill a worker mid-job: when a log line shows a worker on `/faults/slow`, kill its container.
The id in brackets is `<container id>-<process id>`: for `[678cb723d315-7]`, drop the `-7`:
```
docker kill 678cb723d315
```
Its job is taken over by another worker once its 30 s lease runs out.

**Versioning demo:** after the scrape above, change the page and re-scrape:
```
curl -X POST localhost:8080/recipes/test-stew/edit
python -m scraper.start testfaults --incremental
```
"Test stew" now has version 2 (lamb, 45 min) and keeps version 1 (beef, 60 min).

Site B: pages drawn by JavaScript
---------------------------------
Site B (`mealdb` in `sites.yaml`) is a recipe site whose pages are built in the browser: the
server sends an empty page and a script, and the script fetches the recipe as JSON and draws it.
A plain HTTP request sees no recipe and no links. Sites with `render: browser` are fetched with
headless Chromium (Playwright, `scraper/browser.py`), which runs the script and hands the finished
page to the usual cleaning. Other sites still use plain requests.

The test server serves it at `http://spa:8080/spa/` (a second host name for the same container,
so Site B has its own rate limit); from the laptop: http://localhost:8080/spa/.
```
python -m scraper.start mealdb
```
The 120 recipes come from [TheMealDB](https://www.themealdb.com)'s free API (copied with
`python -m testserver.fetch_mealdb` into `testserver/mealdb.json`; their terms allow copying
what the API returns, with credit). Photos stay on TheMealDB's servers and aren't fetched
during a scrape.

To run the browser tests on the laptop: `pip install -r requirements.txt` then
`playwright install chromium` (they're skipped without Chromium).

Scaling workers
---------------
Workers are identical containers that share one job queue in Postgres, so scaling is a matter
of starting more of them:
```
docker compose up -d --scale worker=4      # 4 workers; the others keep running
docker compose up -d --scale worker=1      # back to 1: extra workers finish their job, then stop
```
Always give `--scale`: a plain `docker compose up -d` drops back to one worker. Each site's
rate limit is shared by all workers (`request_interval` in `sites.yaml`), so more workers
don't make a real site get asked faster.

Autoscaling
-----------
The `autoscaler` container starts and stops workers by itself, based on the queue length. It's
off unless you ask for it with a Compose profile (a group of optional services):
```
docker compose --profile autoscale up -d --build --scale worker=4
docker compose logs -f autoscaler          # every decision, with the queue length
docker compose ps -a worker                # running and stopped workers
docker compose --profile autoscale stop autoscaler     # off; then scale by hand again
```
- `--scale worker=4` now sets the **most** workers. The autoscaler starts and stops those four and
  never creates more. At least one always runs.
- One worker per 20 queued jobs (`JOBS_PER_WORKER` in `.env` changes it), checked every 5 s. Extra
  workers start at once, but stop only when they haven't been needed for 30 s, one at a time,
  after finishing their job.
- Leave it off for the failure demos and the benchmark, which need a fixed number of workers.
- It controls Docker through Docker's socket, which is as powerful as Docker itself. With rootless
  Docker, set `DOCKER_SOCKET` in `.env` (see `.env.example`), or it
  keeps restarting with "Permission denied" in its log.

To see it work, scrape Site B (120 recipes queued at once, on our own server):
```
python -m scraper.start mealdb
```

Benchmark
---------
Scrapes the test server's 612 benchmark pages (12 lists + 600 recipes, 0.3 s delay per reply)
from an empty database with N workers, and appends the time to `bench/results.csv`. It uses its
own database (`recipes_bench`) and its own worker containers, so your data is never touched.
With the stack up:
```
python -m bench.run 1
python -m bench.run 2
python -m bench.run 4
```
Chart: open `bench/chart.html` in a browser and choose `bench/results.csv` (no internet or
installs needed; it shows the saved results until you choose a file).

Results on the development laptop (8 cores; Postgres, test server and workers all on it),
two runs per worker count, 612 pages each, 0 retries:

| Workers | Runs | Mean | Pages/min | Speedup | Efficiency |
|---|---|---|---|---|---|
| 1 | 289.0 s, 282.5 s | 285.8 s | 129 | ×1.00 | 100 % |
| 2 | 151.2 s, 156.1 s | 153.6 s | 239 | ×1.86 | 93 % |
| 4 | 80.2 s, 87.9 s | 84.1 s | 438 | ×3.41 | 85 % |

Why the speedup falls behind the ideal, and what limits it: `docs/report_notes.md`.

Export
------
```
python -m scraper.export        # export/<site>.jsonl, one page per line, every version; export/README.md
```
Each line holds a page's URL, site and every version of its cleaned document (scrape time,
content hash, title, recipe fields, content blocks). `export/` is git-ignored: Life & Lemons
content is for private use only and is never put in the repo.

Credits
-------
- Wikibooks recipes: Wikibooks contributors, https://en.wikibooks.org, CC BY-SA 4.0. The test
  fixtures and benchmark pages are copies of two of them (titles numbered in the benchmark copies).
- Site B recipes: [TheMealDB](https://www.themealdb.com), through its free API.
- Life & Lemons (https://life-and-lemons.com): scraped for private use only; nothing from it is
  in this repo.
