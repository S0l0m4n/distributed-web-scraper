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
│                           # full-text search with highlighted snippets, hybrid search over chunks (waits for the
│                           # question's embed_query job), cited answers (POST /ask), graph nodes and their
│                           # neighbours, dead-letter queue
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
├── eval/                   # the evaluation (Part B)
│   ├── questions.json      # the 30 test questions: category, question, expected answer, source URLs (as in
│   │                       # pages.url), related_urls (Recall@5 ignores them), depends_on for link-only hops
│   ├── run.py              # asks each question through POST /ask, has an LLM judge grade the answer
│   │                       # (prompts/judge.md); writes results/<mode>_<setting>.json, or <name>.json with --name
│   ├── report.py           # per-category tables (Recall@5, judge score, refusals, time) from the results;
│   │                       # writes hand_check.csv and prints your agreement with the judge
│   ├── links.py            # graph mode's page finding with and without the link edges (no model calls)
│   └── results/            # one JSON per run: answers, citations, retrieved URLs, verdicts; compare_*.json RAG
│                           # against graph, rag_<setting>.json the chunk sizes, *_before*.json before the fixes
├── graph/
│   ├── ontology.md         # the knowledge graph's 5 node and 9 edge types, entity resolution, provenance
│   └── merge_check.csv     # 20 resolutions (rules 2 and 3) marked by hand: same thing or not
├── scraper/                # our Python package; run modules from the repo root with `python -m scraper.<module>`
│   ├── __init__.py         # empty; marks scraper/ as a package
│   ├── answer.py           # cited answers: ask() runs the embed_query job, then the answer job (top 8 chunks to the
│   │                       # LLM, prompts/answer.md); citations kept only if their quote is in the cited chunk;
│   │                       # sites named in the question: one is searched alone, two or more share the sources;
│   │                       # graph mode takes its sources and facts from graph_retrieve.py;
│   │                       # `python -m scraper.answer "question" [--mode graph]` prints the answer
│   ├── browser.py          # fetch_rendered(): a page drawn by JavaScript, loaded in headless Chromium (Playwright);
│   │                       # one browser per worker, other hosts' requests blocked
│   ├── chunk.py            # chunk_document(): a version's blocks into chunks (small ~200, large ~600 tokens),
│   │                       # each headed by its heading path; tables split between rows with the header repeated;
│   │                       # a "Recipe details" chunk from the recipe fields; store_chunks() for a chunk job;
│   │                       # `python -m scraper.chunk` queues chunk jobs for current versions not chunked yet
│   ├── clean.py            # clean(): page HTML to content blocks (heading, paragraph, list, table, image), clutter
│   │                       # removed; content_links(): (url, text) in page order
│   ├── config.py           # USER_AGENT for every request; load_sites() reads sites.yaml into a dict
│   ├── db.py               # connect() from .env settings; tables (pages, scrapes, jobs, domain_slots, fetches,
│   │                       # document_versions and chunks with search indexes, doc_tables, doc_links,
│   │                       # embedding_cache, users, workers, model_calls) and the current_versions view, created
│   │                       # under a lock; model pseudo-hosts
│   ├── embed.py            # embed jobs: batches of up to 128 texts, only texts not in embedding_cache; the cache is
│   │                       # also the vector store (chunks find their vector by content hash); `python -m
│   │                       # scraper.embed [--limit N]` queues the current chunks not embedded yet (N: a trial)
│   ├── export.py           # `python -m scraper.export`: every document version, one JSON Lines file per site,
│   │                       # plus a README with counts and credits, into export/ (git-ignored)
│   ├── extract.py          # make_document(): clean + recipe fields (embedded JSON-LD, else the blocks) + validation;
│   │                       # ingredients and steps (method) sections; ISO and plain-text times to minutes
│   ├── kg_extract.py       # graph extraction: extract jobs (one per large chunk) ask the LLM for ontology edges
│   │                       # (prompts/extract.md); each edge checked (types, ends, span in chunk), rejects logged;
│   │                       # nodes keyed by normalised name, evidence per chunk; replies cached by text hash;
│   │                       # `python -m scraper.kg_extract [--questions 17-25] [--limit N]` queues them,
│   │                       # once per prompt version; `--rebuild [--check]` stores the graph again from the
│   │                       # cache, then resolves entities
│   ├── graph_retrieve.py   # graph mode's retrieval: question words matched to nodes, a 2-hop walk that doesn't
│   │                       # cross hubs, evidence chunks ranked by distance + hops; facts for the prompt
│   ├── graph_view.py       # graph nodes by name, and the subgraph around one with each edge's sources (API, UI);
│   │                       # `python -m scraper.graph_view "name" [--sources]` prints a node's edges
│   ├── kg_resolve.py       # entity resolution: rule 2 links pages to the pages they link (REFERS_TO edges), rule 3
│   │                       # merges word-order variants; `--check` on the rebuild writes graph/merge_check.csv
│   ├── links.py            # extract_links() from HTML; link_kind(): content, pagination or skip; is_document()
│   ├── models.py           # embed() (Voyage, plain HTTP) and complete() (Anthropic, structured outputs); every
│   │                       # call logged in model_calls with tokens, cost and duration; provider errors become
│   │                       # RateLimited, Temporary or Permanent
│   ├── queue.py            # claim() (highest priority first; lease 30 s for a fetch, 120 s for a model job;
│   │                       # per-host rate limit); enqueue() a model job; finish() (with a model job's result) and
│   │                       # retry() (LostJob if taken over; dead after 5 attempts); queue_links() within limits,
│   │                       # none in incremental scrapes; requeue_dead() for the dead-letter queue
│   ├── retrieve.py         # hybrid(): keyword (full-text, any word) + vector (cosine, exact) chunk search, fused
│   │                       # by rank (RRF); current versions only, testfaults only if named; the question is
│   │                       # embedded by an embed_query job; `python -m scraper.retrieve "question"` prints it
│   ├── retries.py          # outcome() of a status code (done/removed/retry/dead); retry_delay(): backoff, Retry-After
│   ├── schema.py           # Pydantic models: Document (with content_hash), Recipe, Link, the five block types
│   ├── robots.py           # allowed(url): robots.txt check, rules cached per host for 1 hour per worker
│   ├── start.py            # `python -m scraper.start <site> [--max-pages N] [--incremental]`: creates a scrape, queues
│   │                       # its start URLs (or every known page), sets the host's rate limit
│   ├── store.py            # save_fetch() (raw page per scrape; 404/410 marks the page removed, other codes active),
│   │                       # save_version() (new version only on a new content hash, with tables, links and plain
│   │                       # text for search; queues a chunk job for it), reject()
│   ├── urls.py             # normalize(): one spelling per URL, plus the Wikibooks pagination-link rewrite
│   └── worker.py           # the worker loop: claim a job, run_job() hands it to the handler for its kind
│                           # (HANDLERS; unknown kind: dead; model errors: retry, pause the host or dead).
│                           # run_chunk(): store a version's chunks, queue their embeds. run_embed(): embed, cache.
│                           # run_embed_query(): embed a question, cache it. run_answer(): a cited answer.
│                           # run_fetch(): robots.txt check, fetch (plain or browser, per site), build the document;
│                           # then in one transaction save fetch + version (or rejection), queue links, finish.
│                           # Failures: retry or dead. Heartbeat every 5 s in the workers table. SIGTERM: finish
│                           # the job, then exit. Loads the LLM client at start (warm_up)
├── prompts/                # the LLM prompt templates (the brief asks for them in the repo)
│   ├── answer.md           # answer from numbered sources only, in claims citing quotes; refuse when not stated
│   ├── extract.md          # one chunk's relations as edges of the ontology's types, each with an exact span
│   └── judge.md            # grade an answer against the reference: correct, partial or wrong, with a reason
├── specs/                  # Prompts for Claude to make substantial code changes (currently not tracked)
├── testserver/             # our own test site (Compose service testserver, port 8080), never a real site
│   ├── __init__.py         # empty; marks testserver/ as a package
│   ├── fetch_mealdb.py     # one-off download of 120 TheMealDB recipes into mealdb.json
│   ├── main.py             # fault pages (slow, timeout, 429, 503, 500), an editable recipe, 600 benchmark pages
│   │                       # (numbered copies of the two Wikibooks fixtures, BENCH_DELAY per reply); POST /reset;
│   │                       # Site B (/spa/): recipe pages drawn by JavaScript from a JSON API
│   └── mealdb.json         # 120 recipes from TheMealDB's free API (credited in the README)
├── tests/                  # pytest; database tests use recipes_test, tables built once per run, emptied per test
│   ├── conftest.py         # fixtures: conn (empty test database), conn2 (a second "worker" connection),
│   │                       # voyage (a fake Voyage: records requests, no network)
│   ├── fixtures/           # saved Wikibooks pages, unmodified (CC BY-SA): two recipes, Flour, Category:Recipes
│   └── test_<name>.py      # tests for the module of that name: test_queue.py for scraper/queue.py,
│                           # test_autoscaler.py for autoscaler/, test_ui.py for the UI (against a fake API)
├── ui/                     # the web UI (Streamlit): `python -m streamlit run ui/app.py`; talks only to the API
│   ├── Dockerfile          # the UI's own image: python:3.12-slim + ui/requirements.txt + ui/
│   ├── __init__.py         # empty; marks ui/ as a package
│   ├── app.py              # entry point: pages and their URLs (back/forward work), login gate; no sidebar
│   ├── ask.py              # a question (in the URL) and site; the cited answer, each citation's quote with Open
│   │                       # (its document) and the source address; answers kept per session, so reruns don't ask
│   ├── client.py           # every API call (requests; /ask waits up to 70 s); ApiError, SessionExpired (401)
│   ├── dashboard.py        # live (every 5 s): queue, workers, scrape progress, errors and rejections;
│   │                       # admins: start a scrape, dead-letter queue with Retry; log out at the bottom
│   ├── document.py         # tabs: recipe summary, full cleaned page, original page (full height), HTML source;
│   │                       # versions; id and version in the URL; back to the search, or to the answer (from=ask)
│   ├── fmt.py              # times in local time, minutes, safe Markdown links
│   ├── graph.py            # a graph node by name, its direct neighbours drawn (st-link-analysis); click an edge
│   │                       # for its sources, a node to open it
│   ├── header.py           # each page's title, level with blue buttons: Ask, Graph, Search (dashboard) or Back
│   ├── login.py            # login screen (user dropdown), log out, expired token back to login; login cookie
│   ├── requirements.txt    # streamlit, requests, beautifulsoup4, st-link-analysis (the UI image only)
│   ├── safe.py             # scraped text as plain Markdown; fetched pages without scripts (policy allows only
│   │                       # Streamlit's height script, by hash), live site on/off
│   └── search.py           # keywords, site filter, highlighted snippets, pages of 10; no words: all documents;
│                           # search in the URL; title and Open open the document, address opens the site
├── utils/                  # tools for checking things by hand, run from the repo root
│   ├── __init__.py         # empty; marks utils/ as a package
│   └── show_chunks.py      # `python -m utils.show_chunks <url> [small|large]`: print one document's chunks
├── .dockerignore           # keeps .env, .venv, .git and caches out of the image
├── .env.example            # template for .env: Postgres settings, JWT_SECRET, ADMIN_PASSWORD, VIEWER_PASSWORD,
│                           # DOCKER_SOCKET (autoscaler with rootless Docker), model provider keys and model names
├── .gitignore              # .env, .venv/, __pycache__/, export/, other files to ignore
├── CLAUDE.md               # working rules and context for Claude Code
├── Dockerfile              # one image for workers, API and test server: python:3.12-slim + headless Chromium +
│                           # requirements (pip cache kept between builds) + sites.yaml + code + prompts + the two
│                           # fixture pages the benchmark copies
├── README.md               # quick start, how to run the tests, how to use the API and the UI
├── REPORT.md               # report deliverable: sites, architecture, data model, choices, failures, benchmark
├── docker-compose.yml      # services: db (Postgres 16 + pgvector, volume pgdata), worker (scaled with --scale),
│                           # api (port 8000), testserver (port 8080; also host name spa for Site B), ui (port 8501),
│                           # autoscaler (optional: profile autoscale)
├── pyproject.toml          # pytest and ruff settings
├── requirements-dev.txt    # pytest, ruff, httpx, the UI's and autoscaler's packages (development and CI only)
├── requirements.txt        # requests, psycopg, python-dotenv, PyYAML, beautifulsoup4, lxml, pydantic, fastapi,
│                           # uvicorn, PyJWT, bcrypt, python-multipart, playwright (in the image), anthropic
└── sites.yaml              # per site: start URLs, limits, request interval, follow / pagination / exclude / documents
                            # URL patterns, content area and clutter selectors, title prefix, render; sites:
                            # wikibooks, life-and-lemons, and testfaults, bench and mealdb (Site B) on our test
                            # server
```

Local only, not committed: `.env` (real settings), `.venv/` (Python environment).
