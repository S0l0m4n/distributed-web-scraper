# Distributed Web Scraper: Phase 1 Report

- **Author:** Sam (`S0l0m4n`)
- **Date:** 4 December 2026
- **Repository:** <https://github.com/S0l0m4n/distributed-web-scraper>

## Summary

The system scrapes recipe pages from three sites, cleans them into structured documents, keeps every version, and serves them through an authenticated API and a web UI. Identical worker containers share the work. They coordinate only through one Postgres database, which holds the job queue, the rate limits and all the data.

- **Data:** 571 cleaned documents: 254 from Life & Lemons, 120 from Site B and 197 from Wikibooks.
- **Failures:** A killed worker, a timeout, throttling and a page that always fails were each reproduced on our own test server. Each ended as the brief requires.
- **Scaling:** 612 pages took 286 s with one worker and 84 s with four, a speedup of 3.41.
- **Not built:** conditional requests (`ETag` / `Last-Modified`) and the autoscaling bonus. Section 8 lists these and the known limits.

The brief says "crawl"; the code and this report say "scrape". They mean the same thing.

## 1. Theme and sites

The theme is **recipes**. Recipes have the same parts wherever they are published: ingredients, method, servings and times. All three sites therefore fit one document shape, and Phase 2 can ask questions across them, such as "which recipes take under 30 minutes?".

| | Site A: Life & Lemons | Site B: TheMealDB recipes | Site C: Wikibooks Cookbook |
|---|---|---|---|
| Address | `life-and-lemons.com` | `http://spa:8080/spa/` (our test server) | `en.wikibooks.org` |
| Brief's requirement | Mostly static HTML | Content rendered by JavaScript | Pagination, 500+ pages |
| What it is | A WordPress food blog | 120 recipes on pages drawn in the browser | An open-licence cookbook with 3,800+ recipes, listed 200 per page |
| Fetched with | Plain HTTP | Headless Chromium | Plain HTTP |
| Scrape starts at | The recipe category (6 posts per list page) | The recipe list | `Category:Recipes` |
| Request interval | 2 s | 0.5 s | 1 s |
| Last full scrape | 300 pages | 121 pages | 200 pages |
| Documents stored | 254 | 120 | 197 |

List pages are stored raw and their links are followed, but they are not documents. That is why there are fewer documents than pages. On Life & Lemons, 5 more pages were rejected because they contain no ingredients.

**Site B is our own server, not a public site.** Its recipes come from TheMealDB's free API. The server sends an empty page and a script; the script fetches the recipe as JSON and draws it. A plain HTTP request sees no recipe and no links, so the browser is needed. We chose this so that the scrape is repeatable and the data may be included in the export.

**Scrape limits** are set per site in `sites.yaml`: allowed hosts, depth and page count. List pages are depth 0 and "next page" links keep that depth, so a long list doesn't use up the depth limit. Recipes are depth 1, and links on recipe pages are stored but not followed.

## 2. Architecture

### 2.1 Containers

```mermaid
flowchart LR
    U[Browser] --> UI[ui<br/>Streamlit]
    U -->|Swagger| API[api<br/>FastAPI]
    UI --> API
    API --> DB[(db: Postgres 16<br/>queue, seen set, rate limits,<br/>data, search index)]
    W[worker x N<br/>each with its own<br/>robots.txt cache] --> DB
    W --> REAL[Life & Lemons<br/>Wikibooks]
    W --> TS[testserver<br/>Site B, fault pages,<br/>benchmark pages]
```

| Container | Its job |
|---|---|
| `db` | The only thing the other containers share: queue, "seen" set, rate limits, documents and search index |
| `worker` × N | The only component that scrapes. Claims a job, fetches, cleans, saves, repeats |
| `api` | Login, roles, and every read and admin action. Starting a scrape only adds rows to the database |
| `ui` | Login, dashboard, search and document pages. Talks only to the API, so roles are enforced in one place |
| `testserver` | Serves Site B, the pages that fail on cue, and the benchmark pages |

**There is no separate queue or cache container.** Postgres does both jobs (section 5 explains why). The only cache outside it is each worker's copy of the robots.txt rules, held in memory for up to an hour. A killed worker loses nothing but that copy, so workers stay stateless.

Once `.env` has been created from `.env.example`, one command starts everything:

```
docker compose up -d --build --scale worker=4
```

All containers create any missing tables at start-up. `CREATE TABLE IF NOT EXISTS` is not safe when several containers run it at once on an empty database: in our test, 35 of 40 simultaneous calls failed. The schema now runs under a Postgres advisory lock, a mutex inside the database, and 0 of 40 fail.

### 2.2 The life of a URL

A **job** is one URL in one scrape. It is a row in the `jobs` table.

```mermaid
flowchart TD
    N[Link found on a page] --> N1{Right host and pattern,<br/>within depth and page limits,<br/>not seen in this scrape?}
    N1 -- no --> IGN[Not queued]
    N1 -- yes --> Q[queued]
    Q --> A[Worker claims the oldest job<br/>whose host is free,<br/>and books the host's next slot]
    A --> B{Allowed by robots.txt?}
    B -- no --> S[skipped]
    B -- "can't be read" --> T
    B -- yes --> F[Fetch: plain HTTP or browser]
    F --> R{Result}
    R -- "429, 5xx, timeout,<br/>connection error" --> T{Fifth attempt?}
    T -- no --> W[Wait: Retry-After,<br/>or backoff with jitter]
    W --> Q
    T -- yes --> D[dead:<br/>dead-letter queue]
    D -. admin retries .-> Q
    R -- 404 or 410 --> RM[removed:<br/>page marked, versions kept]
    R -- other 4xx --> D
    R -- 2xx --> P{Document URL?}
    P -- no, a list page --> SAVE
    P -- yes --> C[Clean, extract<br/>and validate]
    C -- invalid --> X[Reason recorded] --> SAVE
    C -- valid --> H{Content hash<br/>changed?}
    H -- yes --> NV[New version] --> SAVE
    H -- no --> SAVE[One transaction: raw page,<br/>any version or reason,<br/>new links, job = done]
```

### 2.3 How workers share the queue

- **Claiming:** A worker picks the oldest available job with `SELECT … FOR UPDATE SKIP LOCKED`. The database locks the row, and other workers skip locked rows instead of waiting. Two workers never get the same job.
- **Lease:** A claim lasts 30 s, like a watchdog timer. If the worker dies, the lease runs out and another worker takes the job. The takeover counts as an attempt.
- **Ownership:** Only the worker that owns a job can finish it. If a slow worker's job has been taken over, its late result is discarded.
- **The "seen" set:** The database allows a URL only once per scrape (`UNIQUE (scrape_id, url)`), even when two workers find the same link at the same moment. URLs are normalized first: absolute, lower-case host, no fragment, no tracking parameters, sorted query.
- **One clock:** Leases, rate limits and retry times all use the database's clock, so containers can't disagree about the time.

### 2.4 The shared rate limit

The `domain_slots` table has one row per host, holding the earliest time the next request may go out. A worker can only claim a job whose host is free. It books the host's next slot in the same transaction. This works like time slots on a shared bus, with the database as the arbiter. It is equivalent to a token bucket that holds one token.

The limit therefore holds however many workers run, and a worker never sits waiting on one host while another has work ready. Two workers scraping together took 614 s for 300 Life & Lemons pages (2.05 s per page, limit 2 s) and 217 s for 200 Wikibooks pages (1.08 s per page, limit 1 s).

When a site answers 429 or 503, the whole host is paused until the retry time, not just the one job.

### 2.5 API, UI, tests and CI

- **API:** Every endpoint needs a login except `/health` and the login itself. Passwords are stored as bcrypt hashes, and a login returns a signed token that expires after 8 hours. The `viewer` role can read; the `admin` role can also start scrapes and manage the dead-letter queue. Swagger documentation is at `/docs`. The brief's suggested `/crawls` paths are named `/scrapes`, and `/scrapes`, `/workers` and `/sites` lists were added for the UI.
- **Search:** Postgres full-text search with a GIN index and highlighted snippets. Title matches rank highest, then ingredients and method, then the rest of the page.
- **UI:** A dashboard that updates every 5 s, search with a site filter, and a document page with the cleaned content, the source address and the version history.
- **Tests and CI:** Queue and storage tests run against a real Postgres, not a mock. Cleaning and link tests use saved Wikibooks pages and small hand-written ones, never live sites. On every push, GitHub Actions runs the linter and the tests, then builds both images.

<!-- Image: UI dashboard -->

## 3. A worker crashes mid-job

```mermaid
sequenceDiagram
    participant W1 as Worker 1
    participant DB as Postgres
    participant S as Site
    participant W2 as Worker 2
    W1->>DB: claim a job
    DB-->>W1: job X (attempt 1, lease 30 s)
    W1->>S: GET page X
    Note over W1: docker kill: nothing saved
    W2->>DB: claim a job
    DB-->>W2: not job X, its lease is still live
    Note over DB: 30 s pass, job X's lease runs out
    W2->>DB: claim a job
    DB-->>W2: job X (attempt 2, "worker lost")
    W2->>S: GET page X
    S-->>W2: 200, HTML
    W2->>W2: clean and validate
    W2->>DB: one transaction: raw page, version, links, job X = done
    Note over DB: one copy of everything
```

Nothing is lost, because the job's row stays in the database while the worker is dead. Nothing is duplicated, because a worker saves all its results in the same transaction that finishes the job. A worker that dies before the commit leaves nothing behind.

If a page kills every worker that touches it, it isn't retried forever. After the fifth lost attempt, the job goes to the dead-letter queue.

## 4. Data model

```mermaid
erDiagram
    scrapes ||--o{ jobs : "has"
    scrapes ||--o{ fetches : "made"
    pages ||--o{ fetches : "fetched as"
    pages ||--o{ document_versions : "has versions"
    fetches ||--o{ document_versions : "source of"
    document_versions ||--o{ doc_tables : "contains"
    document_versions ||--o{ doc_links : "contains"

    scrapes {
        int id PK
        text site
        text kind "full or incremental"
        int max_pages
        int max_depth
    }
    jobs {
        int id PK
        int scrape_id FK
        text url "unique per scrape"
        text host
        int depth
        text status
        text worker_id
        timestamptz lease_until
        int attempts
        timestamptz run_after
        text last_error
    }
    pages {
        int id PK
        text url UK
        text site
        timestamptz removed_at "empty while active"
    }
    fetches {
        int id PK
        int page_id FK
        int scrape_id FK
        int status_code
        timestamptz fetched_at
        text html
        text rejected "why validation failed"
    }
    document_versions {
        int id PK
        int page_id FK
        int version "1, 2, 3 per page"
        int fetch_id FK
        text content_hash
        text title
        jsonb blocks
        jsonb recipe
        tsvector search
    }
    doc_tables {
        int version_id FK
        int position
        jsonb header
        jsonb rows
    }
    doc_links {
        int version_id FK
        int position
        text url
        text text
    }
```

Three more tables stand alone: `domain_slots` (the rate limits), `workers` (each worker's last heartbeat) and `users` (logins). The dead-letter queue isn't a separate table: it is the `jobs` rows with status `dead`, which already hold the URL, the last error and the attempt count.

### 4.1 From HTML to a document

1. **Raw page:** The HTML, status code and fetch time are stored before anything is thrown away. There is one row per page per scrape.
2. **Cleaning:** Scripts, styles, menus, headers, footers, forms and per-site clutter are removed. What is left becomes a list of **blocks** in page order: heading (with its level), paragraph, list, table or image. The page is never flattened into one text.
3. **Recipe fields:** Every site gives the same fields: ingredients, steps, servings, times in minutes, category, cuisine, tags and image address. Life & Lemons embeds them in each page as JSON-LD, a standard format written for search engines. On Wikibooks and Site B they come from the blocks, such as the list under the "Ingredients" heading. Missing data stays empty; it is never guessed.
4. **Validation:** Pydantic checks the whole document. A document without a title, content or ingredients is rejected, and the reason is logged and stored with its raw page. A rejected page is a finished job, not a failure.

**Extra content type: tables.** Tables are stored as rows and columns, with the column names separate where the table has them. All 197 Wikibooks documents contain at least one.

**Links.** Each version stores the links in its content area: target address, link text and position on the page. The source page is found through the version.

### 4.2 Versioning

A page gets a new version only when its **content hash** changes. The hash is a SHA-256 of the cleaned title, blocks, recipe fields and links. It plays the role of a CRC: the same content always gives the same value. It covers the cleaned content, not the raw HTML, so a change in a script or a menu doesn't create a false version.

Old versions are never changed or deleted. Our editable test page shows this:

| Test stew | Cook time | Meat | Content hash starts with |
|---|---|---|---|
| Version 1 | 60 min | Beef | `6d4a4a55` |
| Version 2 | 45 min | Lamb | `ca0f271f` |

- **Full scrapes** start at the site's start URLs and follow links. **Incremental scrapes** re-check every known page and follow no links. Both create versions only for changed pages.
- **Removed pages:** A 404 or 410 marks the page removed and keeps its versions. If the page comes back, the mark is cleared.

**Where the other multi-version documents come from:** 8 Wikibooks and 15 Life & Lemons documents also have 2–3 versions. Those sites didn't change their pages. Our own cleaning code changed between scrapes during development, for example when we fixed titles, and that changed the cleaned content. Only the test stew shows a real page edit.

## 5. Technology choices

| Choice | Rejected alternative | Why |
|---|---|---|
| **Python 3.12** (language) | TypeScript / Node | Python has mature libraries for every part of this project, and I already know some. Debugging an unfamiliar language under a deadline was the bigger risk |
| **Postgres as the job queue** | Redis with Celery | See below |
| **Docker Compose** | Kubernetes | Kubernetes manages clusters of machines. This runs on one laptop, and Compose already gives one-command start and `--scale` |
| **Plain SQL with psycopg** | SQLAlchemy and Alembic | The queue depends on exact locking statements. Plain SQL shows them directly, with less to learn |
| **requests** | httpx with async | Parallelism comes from containers, as the brief requires, and the per-host rate limit is the bottleneck. Async would add complexity for no gain |
| **Playwright** (headless Chromium) | Selenium | Playwright is simpler to set up and can wait until a page stops making requests |
| **BeautifulSoup with lxml** | Scrapy | Scrapy is a whole framework with its own scheduler, which would compete with our queue |
| **Pydantic** | Database constraints alone | Constraints can't easily check inside the nested blocks and recipe fields, and their messages make poor rejection reasons |
| **FastAPI** | Flask | FastAPI generates the Swagger documentation and checks inputs. Flask needs add-ons for both |
| **Postgres full-text search** | A search server such as Elasticsearch | Another service to run and keep in step with the database, for a few hundred documents |
| **Streamlit** | React | The UI is plain Python, with no JavaScript build. Function matters more than looks here |

**Why Postgres as the queue.** The deciding reason is the transaction. Saving a page, queueing its links and finishing its job either all happen or none do. With Redis and Celery, the queue and the data would be two separate stores, and a crash between writing to one and the other could leave them disagreeing. Recovery from a dead worker would also be hidden inside a library. Here it is a few lines of SQL that can be read and tested.

The cost is that every worker depends on one database. Section 6.3 shows where that starts to matter.

**Why the browser is set per site.** A browser page takes about 0.7 s, and Chromium adds 100–150 MB of memory per worker while it runs. Only sites marked `render: browser` use it, and a worker starts Chromium only when it gets its first such job. The price is image size: 994 MB instead of 177 MB.

## 6. Fault tolerance and scaling

### 6.1 Running a job twice is harmless

A worker can die after fetching a page but before saving it, so any job may run twice. Every write is therefore **idempotent**: doing it twice gives the same result as doing it once. In embedded terms, every write is like `REG = 5`, never like `REG++`.

| Write | Why a repeat is harmless |
|---|---|
| Raw page | One row per page per scrape; a repeat overwrites it |
| New version | Made only if the hash differs from the latest version. The page's row is locked meanwhile, so two workers can't both make version 3 |
| Tables and links | Written only together with a new version |
| New jobs | The "seen" set refuses duplicates |
| Finishing the job | Only the current owner can |
| Progress figures | Counted from the jobs, never kept as running totals |

### 6.2 The failure scenarios

All of these ran on our own test server, never a real site. A failed attempt is retried after 5, 10, 20 and 40 s, plus up to 1 s of random jitter so that retries don't all fire together. If the site sends `Retry-After`, that wait is used instead. A worker never sleeps through a retry wait: the time is stored on the job and the worker moves on to other work.

| Scenario | What the test server does | Result in the database |
|---|---|---|
| Worker killed mid-job | Answers after 8 s, so `docker kill` lands mid-job | `done` on attempt 2, noted "worker lost (lease expired)". One raw page and one version stored |
| Network timeout | Waits 15 s on the first two requests (the worker's limit is 10 s), then answers | `done` on attempt 3 |
| Throttling | Answers 429 with `Retry-After: 5` once | `done` on attempt 2. The whole host waits 5 s |
| Server unavailable | Answers 503 once | `done` on attempt 2 |
| Page that always fails | Always answers 500 | `dead` after 5 attempts, with the error "HTTP 500" |

An admin can retry a dead job from the UI or the API, which resets its attempts. Other 4xx answers, such as 403, go to the dead-letter queue at once, because repeating the request won't help. An unexpected error in our own code counts as a failed attempt too, so an odd page can't crash workers forever.

### 6.3 Scaling benchmark

**Setup:** 612 pages on our test server: 12 list pages and 600 recipe pages. The recipe pages are numbered copies of two real Wikibooks pages, about 65 KB each, so each costs the worker what a real page costs. Every reply waits 0.3 s to stand in for the network. The rate limit is 50 requests/s, which is never reached.

Each run started from an empty database with new worker containers. Each worker count ran twice, in the order 1, 2, 4, 1, 2, 4, so that a slow change in the laptop's load would affect all counts equally. The laptop has 8 cores, shared by the workers, Postgres and the test server. Every run finished all 612 jobs with 0 retries.

| Workers | Runs | Mean time | Pages/min | Speedup | Efficiency |
|---|---|---|---|---|---|
| 1 | 289.0 s, 282.5 s | 285.8 s | 129 | ×1.00 | 100 % |
| 2 | 151.2 s, 156.1 s | 153.6 s | 239 | ×1.86 | 93 % |
| 4 | 80.2 s, 87.9 s | 84.1 s | 438 | ×3.41 | 85 % |

<!-- Image: benchmark chart (bench/chart.html) -->

**Reading the results.** One worker spends about 0.47 s per page: 0.3 s waiting for the server and 0.17 s on our own work, which is parsing, cleaning and about five database round trips. The waiting scales perfectly, because each worker waits for its own reply. Our own work doesn't quite. Perfect scaling would take 71 s with four workers; we took 84 s.

**Where the speedup stops growing, and why.** At four workers the curve bends but hasn't flattened. We didn't run more than four, so we haven't measured where it does. These are the causes we expect; we didn't measure them one by one:

- **One host slot:** All 612 pages are on one host, so every claim updates the same `domain_slots` row. A worker that arrives while another is booking finds nothing and sleeps for at least 50 ms. This is the price of a rate limit that holds across all workers.
- **One database:** Every page costs several round trips and row locks. More workers means more waiting on each other.
- **Shared CPU:** Workers parsing pages compete with Postgres and the test server for the same 8 cores.
- **Start and end:** Each list page links to the next, so there is little to share out at first. At the end, some workers are idle while the last pages finish.

**On a real site the ceiling comes much sooner: it is the rate limit.** At 1 request/s, Wikibooks gives at most 60 pages per minute, whatever the number of workers. More workers help only when the pages are spread over many hosts, or when a site allows a high rate.

The two runs of each count differ by 2–10 %, so smaller differences mean nothing. To go further, we would run 8 workers and time the claims and idle sleeps.

### 6.4 A deadlock found by the benchmark

The first four-worker run sent 166 of 612 jobs to the dead-letter queue with "deadlock detected". When a worker saves a page, Postgres puts a light lock on the scrape's row, because the saved page refers to it. The worker then asked for a full lock (`FOR UPDATE`) on the same row, to count the scrape's pages safely. Two workers, each holding the light lock and wanting the full one, waited for each other.

The fix is a slightly weaker lock, `FOR NO KEY UPDATE`. It still makes workers queue links one at a time, but it doesn't conflict with the light lock. A test with two connections reproduces the problem: it failed before the fix and passes after. The benchmark was then run again from scratch, and the results above are from after the fix.

Real sites had hidden the bug. At one page every 1–2 s, two workers rarely finish at the same moment, and the retries absorbed any clash. Even in the failed run no job was lost: each was in the dead-letter queue with its error.

## 7. Compliance

### 7.1 Rules for every site

- **Identification:** Every request carries `OnRampScraperBot/0.1 (+https://github.com/S0l0m4n/distributed-web-scraper)`. The repository is the contact address.
- **robots.txt:** Each job's URL is checked before it is fetched, and a forbidden one ends as `skipped`. If robots.txt can't be read because of a server or network error, nothing is fetched and the job is retried later. If the site has none (4xx), everything is allowed, as the standard (RFC 9309) says.
- **Rate limits:** One limit per host, shared by all workers (section 2.4).
- **No bypassing:** No logins, paywalls or CAPTCHAs, and no attempt to avoid bot detection.

Dated copies of both real sites' robots.txt, and the clauses quoted from all the terms, are in `docs/compliance/`.

| | Life & Lemons | TheMealDB (Site B's data) | Wikibooks |
|---|---|---|---|
| robots.txt | Everything allowed except `/wp-admin/` | Our own server allows everything | `/w/`, `/api/` and `/wiki/Special:` are among the forbidden paths |
| Terms | Copies for private use only; no re-posting of entire recipes; no commercial use | API content may be copied and modified; their website may not be scraped; credit required | Text under CC BY-SA; automated use must not be disruptive; Wikimedia Robot Policy applies |
| Our rate limit | 1 request per 2 s | 1 page per 0.5 s, on our own server | 1 request per s (the policy asks for an average below 20 per s) |

### 7.2 Life & Lemons

The site's terms allow copies "for private use only". We use the pages for this course exercise and nothing else. Nothing from the site is in the public repository: no saved pages, no test data and no export. The export goes only to the instructor, for assessment. This report shows no recipe from the site.

### 7.3 TheMealDB

We never scrape TheMealDB's website. The 120 recipes were downloaded once through the official API, in two requests, with the free key offered for educational use. Photos are not copied, and the scraper's browser blocks requests to other hosts. The recipes' source is [TheMealDB](https://www.themealdb.com).

### 7.4 Wikibooks, and one deviation

The "next page" link of the recipe list points to `/w/index.php?title=Category:Recipes&pagefrom=…`, which robots.txt forbids. The same list is served at `/wiki/Category:Recipes?pagefrom=…`, which robots.txt allows, so we rewrite those links and only those. Edit and history links stay blocked.

This follows robots.txt, **but it departs from one rule of the Wikimedia Robot Policy**, which asks bots to use `/wiki/` addresses with no query parameters. The other way to list a category, the Action API, is under `/w/` and therefore also forbidden by robots.txt. The effect is small: one such request per 200 recipes.

Wikibooks recipes are by Wikibooks contributors, <https://en.wikibooks.org>, licensed under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Every stored page keeps its source address, where the page history lists its authors. The repository contains three unmodified Wikibooks pages as test data, and the benchmark serves numbered copies of two of them.

## 8. Not built, and known limits

**Not built**

- **Conditional requests (`ETag` / `Last-Modified`):** The brief asks for these where a site supports them. Wikibooks sends `Last-Modified`, and answered our manual test with 304 and 0 bytes instead of about 70 KB. Life & Lemons sends neither header. We always download the page and compare the content hash, so every change is still detected; only the bandwidth saving on Wikibooks is missing. It was left out for lack of time. It needs two more columns, the request header, a 304 branch in the worker, and tests.
- **Autoscaling (bonus):** Workers are scaled by hand with `--scale`.
- **Duplicate recipes:** Life & Lemons republishes some recipes under a second address. Each address becomes its own document, so near-identical recipes can appear in search. The content hash is compared only between versions of the same page.

**Known limits**

- **Redirects:** A plain request follows redirects by itself. The address it lands on isn't checked against robots.txt and doesn't book a rate-limit slot. The page is stored under the address we asked for.
- **Requests outside the rate limit:** Downloading robots.txt doesn't book a slot. That is at most one extra request per worker per host per hour. On Site B, each page also loads its JSON, so the real rate is about two requests per slot. For a public JavaScript site we would double the interval.
- **Pages that never go quiet:** The browser waits until a page stops making requests. A site that polls forever would time out, and would need a setting to wait for a particular element instead.
- **The lease isn't renewed:** A job that takes longer than 30 s is taken over while its first worker is still running. The result is still correct, because only the owner can finish the job, but the work is done twice. Typical jobs take far less than 30 s.
- **One database:** If Postgres stops, so does everything else. The workers exit and Docker restarts them until it is back.
