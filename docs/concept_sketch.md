# Recipe Scraper — Phase 1 Concept Sketch

* **Author:** Sam (S0l0m4n)
* **Version:** v6, 1 Dec 2026. Rewritten to match the build up to step 6a-2. Earlier versions are in git history.
* **Due:** Phase 1 working by Thu 3 Dec 2026. Report and video (≤ 10 min) submitted Fri 4 Dec.
* **How to read it:** this is what the finished system does and why. It isn't a to-do list. Exact columns, SQL, timings and library details are decided when each step is built. `docs/repo_layout.md` lists the files that exist today; `git log` shows progress.
* **Words:** the brief says "crawl", the code says "scrape". They mean the same thing.

---

## 1. What we are building

A system that visits recipe web pages, saves exactly what each page returned, strips out the clutter (ads, menus, scripts), and keeps the useful structure (title, headings, ingredient lists, method steps, tables) as separate pieces. It keeps every version of a page when the page changes. The work is shared by several identical **worker** programs, each in its own container, so one worker can be killed and another picks up its unfinished job. Workers coordinate only through one shared **Postgres** database. People use the data through a password-protected web API and a simple web UI with a dashboard, search and a document view. Phase 2 will add AI question-answering on top of the same data, so page structure, links and versions must be kept, not flattened into one blob of text.

---

## 2. Sites

| Site | What it is | Fetched with | Brief requirement | Limits (`sites.yaml`) |
|---|---|---|---|---|
| **A — Life & Lemons** (`life-and-lemons.com`) | A WordPress food blog: 373 posts, about 300 of them recipes. Each recipe page carries full machine-readable recipe data (section 8) | Plain HTTP | Mostly static HTML | 200 pages, depth 2, 1 request every 2.5 s |
| **B — Local JavaScript site** (our test server, recipes copied from TheMealDB's public API) | Pages that build themselves in the browser | Headless browser | Content rendered by JavaScript | about 150 pages, depth 2, 5 requests/s. Starts with 20 recipes |
| **C — Wikibooks Cookbook** (`en.wikibooks.org`) | An open-licence wiki cookbook. `Category:Recipes` lists 200 recipes per page, 3,800+ in total | Plain HTTP | Pagination, 500+ pages | 600 pages, depth 1, 1 request/s |
| Benchmark (test server) | Generated pages | Plain HTTP | Scaling benchmark | 600 pages, rate not the bottleneck |

- `max_pages` counts every job in a scrape, list pages included. It's a chosen limit: at 4,000, Wikibooks would be scraped whole, just slowly. An admin can override it when starting a scrape.
- Wikibooks uses depth 1. Recipe pages link to ingredient and technique pages (`Cookbook:Flour`), which would fill `max_pages` before the later category pages are reached. At depth 1, list pages are depth 0, recipes are depth 1, and links on recipe pages aren't followed: a 600-page scrape is about 3 list pages and 597 recipes.

**Compliance, for every site:**
- Check robots.txt before every request. Keep dated copies of each site's robots.txt and terms page in `docs/compliance/` for the report.
- Identify ourselves: User-Agent `OnRampScraperBot/0.1 (+https://github.com/S0l0m4n/distributed-web-scraper)`. The repo URL is the contact, so no personal email goes out with every request.
- Never log in, never get around bot detection.
- Wikibooks' "next page" links point to `/w/index.php?title=Category:Recipes&pagefrom=…`, and robots.txt disallows `/w/`. The same listing is served at `/wiki/Category:Recipes?pagefrom=…`, which is allowed, so we rewrite those links (only those) before queueing them. Edit and history links stay under `/w/` and stay blocked. This keeps to robots.txt as written; the report and the email to the instructor say so openly.
- The data export goes to the instructor only, not into the public repo (Life & Lemons allows copies for private use). Credit Wikibooks (CC BY-SA) and TheMealDB in the README and report.
- The benchmark and the failure demos use only our test server, never a real site.

---

## 3. The big picture

```mermaid
flowchart LR
    U[You / marker<br/>in a browser] --> UI[ui<br/>Streamlit]
    UI --> API[api<br/>FastAPI]
    API --> DB[(db<br/>Postgres 16)]
    W[worker × N<br/>same image, --scale] --> DB
    W --> REAL[Life & Lemons<br/>Wikibooks]
    W --> TS[testserver<br/>site B, faults,<br/>benchmark pages]
    AS[autoscaler<br/>bonus] -.-> DB
```

| Container | Its job |
|---|---|
| `db` (Postgres 16) | The only thing containers share: the job queue, the "seen" list, per-site rate limits, all data, the search index |
| `worker` × N | The only thing that fetches pages. Claims a job, fetches, processes, saves, repeats |
| `api` | Login, roles, and every read and admin action. Never fetches pages |
| `ui` | Web pages for people. Talks only to the api, so roles are enforced in one place |
| `testserver` | Plays site B, misbehaves on request for the failure demos, serves the benchmark pages |
| `autoscaler` (bonus) | Adds or removes workers based on queue length |

- Starting a scrape means adding rows to the database: one scrape record plus one job per start URL. Today that's `python -m scraper.start <site>`; later the api's "start scrape" calls the same function.
- Tables must exist before workers and the api use them, and must be created safely when several containers start at once (open question 2).
- Every setting comes from environment variables (`.env`, with `.env.example` committed) or `sites.yaml`.

---

## 4. Main technology choices

The report needs one rejected alternative per main choice.

| Choice | What it does for us | Rejected alternative, and why |
|---|---|---|
| **Python 3.12** | Every component we write | TypeScript/Node: a language Sam can't debug under time pressure |
| **Docker + Compose** | Each component in its own container (like a firmware image: built once, runs the same everywhere). One command starts everything; `--scale worker=N` adds workers | Kubernetes: built for clusters of machines, far too much setup for one laptop |
| **Postgres as queue and store** | One database holds the job queue, the "seen" list, rate limits, data and search. Saving a page's results and finishing its job happen in one transaction: all of it or none of it | Redis plus a queue library (Celery, Dramatiq): a second store to run, a crash between the two can leave them disagreeing, and dead-worker recovery is hidden inside a library instead of shown |
| **Plain SQL through psycopg** | Our code sends SQL directly and creates its own tables | SQLAlchemy + Alembic: more to learn in a week. During development we wipe and re-scrape when tables change |
| **requests** | Fetches plain pages, one at a time per worker | httpx with async: parallelism comes from more containers (the brief says threads inside one container don't count), and per-site rate limits are the bottleneck anyway |
| **Playwright** | Drives a real browser with no window, for pages that build themselves with JavaScript. Site B only: a browser costs hundreds of MB of memory | Selenium: older, slower to set up, no built-in "wait until this element appears" |
| **BeautifulSoup + lxml** | Turns HTML into a tree we can search ("every item in the ingredients list"). The brief forbids regex for this | Scrapy: a whole scraping framework with its own scheduler, which would replace our queue rather than sit inside it |
| **Pydantic** | Checks each cleaned document has the right shape before it's saved | Database rules alone: they can't check inside the flexible recipe fields, and their error messages are poor |
| **FastAPI** | The web API; writes the Swagger documentation page automatically | Flask: no automatic documentation or input checking |
| **Streamlit** | Web pages written as a plain Python script, no HTML or JavaScript | React: JavaScript, build tools and frontend skills, all for 5 points |
| **pytest, ruff, GitHub Actions** | Tests, lint, and CI on every push | — |

---

## 5. The job queue

A **job** is one URL in one scrape: "fetch this page, process it, save the results, queue its links". Jobs are rows in the `jobs` table. A scrape starts with the site's start URLs and grows as workers read pages: a breadth-first walk of a tree you can only discover by visiting each parent.

How it works (the core of the 25-point section; built and tested):
- **Claiming.** A worker takes the oldest available job and marks it as its own. The database locks the row while it does this and other workers skip locked rows, so two workers never get the same job and nobody waits (`FOR UPDATE SKIP LOCKED`).
- **Lease.** A claim lasts 30 s, like a watchdog. If the worker dies, the lease runs out and the next worker that looks for work takes the job over. Nothing is lost.
- **Takeover counts as an attempt,** noted as "worker lost". A page that crashes every worker that touches it ends in the dead-letter queue instead of being retried forever.
- **Only the owner can finish a job.** A slow worker whose lease ran out finds its result discarded, so it can't overwrite the new owner's work.
- **All or nothing.** Saving the results, queueing the links and finishing the job happen in one transaction.
- **One job at a time per container.** Scaling is only by adding containers, which also keeps the benchmark honest.
- **One clock.** All timing (leases, rate limits, retry times) uses the database's clock, so containers can't disagree.

Still to build:
- **Retries.** A temporary failure puts the job back in the queue with a "not before" time (section 7). The worker moves on to other jobs meanwhile.
- **Dead-letter queue (DLQ).** After N attempts (about 5) a job is marked dead. It keeps its URL, last error and attempt count. An admin can retry it, which resets its attempts. There's no separate DLQ table: a dead job is a `jobs` row.
- **When a scrape is finished:** it has no waiting or running jobs left.

Job statuses:

| Status | Meaning |
|---|---|
| `queued` | Waiting to be claimed, possibly not before a retry time |
| `running` | Claimed by a worker whose lease is live |
| `done` | Finished. Includes pages rejected by validation, with the reason recorded |
| `skipped` | robots.txt forbids it |
| `removed` | The page is gone (404 or 410) |
| `dead` | Failed too many times: in the DLQ |

Today's single `failed` status is replaced by retries and `dead`.

---

## 6. The life of a URL

```mermaid
flowchart TD
    A[Claim the oldest available job<br/>whose site may be contacted now] --> B{Allowed by robots.txt?}
    B -- no --> S[skipped]
    B -- yes --> F[Fetch: plain HTTP or browser]
    F --> R{Result}
    R -- 429 / 503 / timeout / connection error --> T{Attempts left?}
    T -- yes --> Q[Back to queued,<br/>not before backoff or Retry-After]
    T -- no --> D[dead: in the DLQ]
    R -- 404 / 410 --> RM[Page marked removed,<br/>old versions kept]
    R -- 200 --> RAW[Keep the raw page]
    RAW --> P{Document URL?<br/>per sites.yaml}
    P -- no, a list page --> L[Queue its links]
    P -- yes --> C[Clean into blocks,<br/>extract recipe fields, tables, links]
    C --> V{Valid?}
    V -- no --> X[Record the reason]
    V -- yes --> H{Content changed?}
    H -- yes --> NV[New version]
    H -- no --> NC[No new version]
    NV --> L
    NC --> L
    X --> DONE
    L --> DONE[done<br/>all of this in one transaction]
```

Which links become new jobs:
- **Same site only,** matching the site's "follow" patterns and not its "exclude" patterns (for example WordPress comment, print and feed links). Patterns live in `sites.yaml`.
- **Depth:** start URLs are depth 0. A content link adds 1. A pagination link ("next page") keeps the depth of the page it was found on, so a 20-page category list doesn't run out of depth. Nothing deeper than `max_depth` is queued.
- **Page count:** nothing is queued once the scrape has `max_pages` jobs.
- **One spelling per URL:** every link is normalized before queueing: made absolute, scheme and host lower-cased, default port, `#fragment` and tracking parameters (`utm_*`, `fbclid`, `gclid`) dropped, query sorted, Wikibooks pagination links rewritten (section 2). Trailing slashes are left alone: WordPress URLs end in `/` and wiki URLs don't, and changing either points at a different page.
- **The "seen" list:** a URL can be queued once per scrape. The database refuses a second copy, even when two workers find the same link at the same moment. This also stops loops (A → B → A).
- **List pages aren't documents.** A Wikibooks category page is fetched, kept raw and has its links followed, but only URLs matching the site's document pattern are cleaned into documents and made searchable.

---

## 7. Politeness

- **robots.txt:** every URL is checked before it's fetched. Each worker keeps each site's robots.txt in memory for up to an hour, then fetches it again. It's only a cache, so a killed worker loses nothing. Blocked URLs end as `skipped`.
- **Shared per-site rate limit:** the database holds, for each site, the earliest time its next request may go out. A worker only claims a job whose site is free now, and books that site's next slot in the same step. So 8 workers and a limit of 1 request/s still send at most 1 request/s in total, and no worker sits waiting for a slow site while another site has work ready. Fetching robots.txt books a slot too. *Embedded comparison:* time slots on a shared bus, with the database as the arbiter. This replaces today's 1-second pause in each worker, which doesn't limit the total. It's a token bucket holding one token; the report says why that's enough.
- **Backoff:** on 429, 503, a timeout or a connection error, wait before retrying, doubling the wait each time, plus a small random amount (jitter) so retries don't all fire together. If the site sends `Retry-After`, that wins. The wait is stored on the job as its "not before" time, so the worker never sleeps on it.

---

## 8. Data processing and storage

1. **Raw pages.** Every fetch keeps the HTML, status code and fetch time. A repeat of the same job overwrites rather than adds a copy.
2. **Cleaning.** Remove scripts, styles, menus, footers, ads and share buttons (per-site lists in `sites.yaml`), find the main content area, and walk it in order into **blocks**: heading (with its level), paragraph, list, table, image (alt text and URL only).
3. **Recipe fields.** One common shape for all sites, so Phase 2 can ask "recipes under 30 minutes across all sites":

   | Field | Notes |
   |---|---|
   | ingredients | list of lines, **required** |
   | servings | text, e.g. "4" or "8–10" |
   | prep, cook and total time | whole minutes |
   | category, cuisine, tags | text |
   | image URL | |
   | extra | anything only one site has (e.g. Wikibooks difficulty) |

   Where they come from:
   - **Life & Lemons:** each recipe page embeds a block of recipe data written for search engines (JSON-LD, using the shared schema.org `Recipe` vocabulary). Reading it is ordinary JSON parsing, so it's within the "no AI extraction" rule. Confirmed on two pages.
   - **Wikibooks:** the recipe's info box, read with selectors (short patterns such as "the cell next to *Servings*"). Not checked yet.
   - **Site B:** selectors, after the browser has built the page.

   Missing data stays empty, never guessed. The blocks always come from the visible page; the embedded data only fills the recipe fields.
4. **Validation.** Every cleaned document is checked before it's saved. The brief's minimum: ID, URL, site, title, content blocks, content hash, scrape time, version. An invalid document is rejected and the reason logged and stored next to its raw page.
5. **Extra content type: tables,** stored as rows and columns. Life & Lemons has none on recipe pages; Wikibooks' info box is the likely one (to confirm on saved pages early in that step).
6. **Links.** For each version, the links on the page: target URL, link text, and position on the page (a page can link to the same target twice).
7. **Versions.** A version is a snapshot of a page's cleaned content. A page gets a new version only when its cleaned content changes, detected with a **content hash** (a fingerprint of the content, like a CRC). The hash covers the cleaned content, not the raw HTML: raw HTML changes on every request (ads, timestamps). Old versions are never changed or deleted. A page that returns 404 or 410 is marked removed and keeps its versions.

   | Version | When | What happened |
   |---|---|---|
   | 1 | scrape 6 | first seen |
   | — | scrape 9 | nothing changed: no new version |
   | 2 | scrape 12 | test copy edited: 60 → 45 min |

8. **Re-scrapes.** A *full* scrape starts from the start URLs and follows links. An *incremental* scrape re-queues every known page of the site, and the content hash decides what changed. `ETag`/`Last-Modified` headers (the server saying "unchanged since…") are added if time allows; Life & Lemons sends neither, so the hash is needed anyway. Real sites rarely change in a week, so the versioning demo edits a page on the test server between two scrapes.
9. **Search.** Postgres's built-in full-text search with an index, returning snippets with the matching words highlighted (the brief rules out `LIKE '%term%'`).
10. **Schema changes.** During development, wipe the data and re-scrape. Once the final demo data is collected, avoid changes. Re-cleaning stored HTML with new code would change hashes and create false new versions.

---

## 9. Surviving failure

**Idempotency:** a job may run twice (a worker killed after fetching but before saving), and running it twice must leave the database the same as running it once. *Embedded comparison:* `REG = 5` is safe to repeat, `REG++` isn't. Every write is the first kind:

| Write | Why a repeat is harmless |
|---|---|
| Raw page | One per page per scrape; a repeat overwrites it |
| New version | One per page per content hash. Version numbers are assigned while the page is locked, so two workers can't both make "version 3" |
| Links, tables | Written only together with a new version |
| Child jobs | The "seen" list refuses duplicates |
| Finishing the job | Only the current owner can |
| Progress figures | Counted from job statuses, never kept as `+1` counters |

**What each failure ends as:**

| What happened | Job ends as |
|---|---|
| 429, 503, timeout, connection error, other 5xx | retried with backoff, then `dead` after N attempts |
| A bug in our code on an odd page | counted as an attempt, retried, then `dead` |
| Worker killed or out of memory | lease expires, job taken over and counted as an attempt, `dead` if it keeps happening |
| 404 or 410 | `removed`; page marked removed, versions kept |
| Blocked by robots.txt | `skipped` |
| Fetched but fails validation | `done`, with the reason recorded; not retried |

**A worker killed mid-job** (this diagram goes in the report):

```mermaid
sequenceDiagram
    participant W1 as Worker 1
    participant DB as Postgres
    participant W2 as Worker 2
    W1->>DB: claim job X (owner W1, lease 30 s)
    W1->>W1: fetching page X…
    Note over W1: docker kill: nothing saved
    W2->>DB: look for work
    Note over DB: X's lease has run out, so X is available
    DB-->>W2: claim job X (owner W2, attempt 2, "worker lost")
    W2->>W2: fetch and process X
    W2->>DB: one transaction: results, links, X = done
    Note over DB: one copy of everything
```

**Video demos,** all against the test server:

| Scenario | Test server does | We expect |
|---|---|---|
| Worker killed mid-job (`docker kill`) | a slow page, so the kill lands mid-job | another worker finishes it within about 30 s; no duplicates |
| Network timeout | too slow for the first 2 tries, then answers | retries with growing waits, then success |
| Throttling | 429 with `Retry-After: 5` | the retry waits 5 s, then succeeds |
| URL that always fails | always 500 | `dead` after N attempts; admin retries it from the UI |

Each is shown on the dashboard and in `docker compose logs -f worker`.

---

## 10. Data model

| Table | One row is | Today |
|---|---|---|
| `scrapes` | one scrape run, with its limits copied from `sites.yaml` at start (so editing the file doesn't change a running scrape). Later also: full or incremental, running or finished | yes |
| `jobs` | one URL in one scrape: the queue, the "seen" list and the DLQ in one table | yes |
| `pages` | one URL we know about: active or removed, and its latest version | yes, holding raw HTML for now |
| raw fetches | one fetch: HTML, status code, time, rejection reason if any | in step 8 |
| document versions | one cleaned version: title, blocks, recipe fields, content hash, search index | in step 8 |
| tables, links | extracted from one version | in step 8 |
| per-site rate limit | one site's next free time slot | in step 6c |
| `workers` | one worker container's last heartbeat, for "active workers" | with the api |
| `users` | a login: name, password hash, role | with the api |

- No `sites` table: `sites.yaml` is the only site configuration, and scrapes, jobs and pages store the site's name.
- The brief's "document" is a page together with its versions; "current" is the latest one.
- Phase 2: blocks keep headings and order for splitting text into chunks; recipe fields and links feed a graph (recipe → ingredient → cuisine); vector search can be added to the same database.

---

## 11. API and UI

Every endpoint needs a login except `/health` and the login itself. Admins can do everything viewers can. Logging in returns a signed token carrying the user's name and role, checked on every request. Passwords are stored only as hashes. The two users (`admin`, `viewer`) come from `.env`. FastAPI publishes the Swagger documentation at `/docs`.

| Endpoint | Role | Purpose |
|---|---|---|
| `POST /auth/login` | public | name and password in, token out |
| `POST /scrapes` | admin | start a scrape: site, full or incremental, optional `max_pages` |
| `GET /scrapes`, `GET /scrapes/{id}` | viewer | progress (jobs by status) and recent errors |
| `GET /pages/{id}/raw` | viewer | raw HTML and fetch details |
| `GET /documents`, `GET /documents/{id}` | viewer | cleaned documents, filterable by site, paginated |
| `GET /documents/{id}/versions` | viewer | version history |
| `GET /search?q=&site=` | viewer | full-text search with highlighted snippets |
| `GET /dlq`, `POST /dlq/{id}/retry` | admin | dead jobs, and retrying one |
| `GET /health` | public | database reachable, queue length, active workers |

UI views (Streamlit, refreshing every few seconds):
1. **Login.**
2. **Dashboard:** scrape progress, queue length, active workers, recent errors. Admins also get "Start scrape" and the DLQ with "Retry" buttons.
3. **Search:** keyword box, site filter, results with highlighted snippets.
4. **Document:** cleaned blocks in order, source URL, version history.

---

## 12. The test server

A small web app in its own container:
1. **Site B:** recipe and list pages built by JavaScript in the browser, filled once from TheMealDB's API.
2. **Faults on demand:** slow replies, 429 with `Retry-After`, 503, dropped connections, a URL that always fails.
3. **Page edits:** an admin endpoint that changes a page between two scrapes, for the versioning demo.
4. **Benchmark pages:** 500+ generated pages with a fixed delay per reply.

---

## 13. Tests and CI

- The brief requires unit tests for URL normalization, robots.txt checks, change detection and HTML cleaning, using saved HTML files (`tests/fixtures/`), never live sites.
- Queue and database tests run against a real throwaway Postgres (`recipes_test`), never mocks: claiming, leases, takeover, owner-only finish, and later the rate limit, retries and the DLQ.
- Recipe extraction is tested on saved pages from each site.
- CI on every push: ruff, pytest with a Postgres service, and a build of every container image.

---

## 14. Benchmark

- Scrape the same 500+ test-server pages with 1, 2 and 4 workers from an empty database, with a fixed delay per page to imitate the network and a rate limit high enough not to matter. Record total time and pages per minute; chart them.
- Expect close to 2× at 2 workers and less than 4× at 4: the laptop's cores are shared with Postgres, the test server and the parsing, and every page costs several database round trips. Also measure how long the claim takes, to show whether the queue itself slows things down.
- A second run with a low rate limit shows the other ceiling: more workers can't beat the per-site limit.

---

## 15. Code still to come

`docs/repo_layout.md` lists what exists. Likely additions, exact split decided per step:

```
scraper/robots.py      robots.txt fetch, in-memory cache, check
scraper/ratelimit.py   per-site time slots (may live in queue.py instead)
scraper/fetch.py       plain HTTP and browser fetching
scraper/clean.py       HTML to blocks, tables, links
scraper/extract.py     recipe fields from embedded data or selectors
scraper/schema.py      Pydantic models
api/                   FastAPI app
ui/                    Streamlit app
testserver/            site B, faults, page edits, benchmark pages
autoscaler/            bonus
bench/                 benchmark runner and chart
tests/fixtures/        saved HTML pages
docs/compliance/       dated robots.txt and terms copies
```

---

## 16. Open questions

1. **Slow browser jobs vs the 30 s lease:** renew the lease while a job runs, or give browser jobs a longer lease? Decide with site B (step 11).
2. **Creating tables when several containers start at once:** today `restart: on-failure` hides the clash. Fix before the api container arrives: a one-shot setup container, or a database lock around table creation.
3. **Life & Lemons start URL:** the home page plus category pages, or its sitemap (lists all 373 posts)? And which URL pattern means "recipe". Settle before its first scrape.
4. **Wikibooks recipe fields and tables:** confirm the info box on saved pages before writing the extractor.
5. **Removed pages:** only on 404/410, or also pages a full scrape no longer finds? Current answer: only 404/410.
6. **Site B optional:** get it from the instructor in writing.

**Optional, if time allows:** autoscaler (bonus 5 points), duplicate-content check after a site's first real scrape, storing redirected pages under their final URL, Python `logging` instead of `print`, one active scrape per site.
