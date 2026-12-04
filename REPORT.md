# Distributed Web Scraper: Phase 1

- **Author:** Sam Abousaid (`S0l0m4n`)
- **Date:** 4 December 2026
- **Repository:** <https://github.com/S0l0m4n/distributed-web-scraper>

## Summary

We have built a system that scrapes recipe pages from three sites, cleans them into structured documents and keeps every version of them. The documents are served through an authenticated API and a web UI. The scraping is shared between a number of identical worker containers, which coordinate only through a single Postgres database. This database holds the job queue, the rate limits and all of the data.

Here are the main results:

- **Data:** We collected 571 cleaned documents: 254 from Life & Lemons, 120 from Site B and 197 from Wikibooks.
- **Failures:** We reproduced a killed worker, a timeout, throttling and a page that always fails on our own test server. Each one ended as the brief requires.
- **Scaling:** Scraping 612 pages took 286 s with one worker and 84 s with four, a speedup of 3.41.
- **Autoscaling (bonus):** An optional container starts and stops workers based on the length of the queue. In our tests it went from one worker to four and back again, and no job was lost or retried.
- **Not built:** We did not get to conditional requests (`ETag` / `Last-Modified`). This is discussed in section 8, along with the known limits of the system.

Note that the brief says "crawl", whereas our code and this report say "scrape". They mean the same thing.

## 1. Theme and sites

Our theme is **recipes**. A recipe has the same parts wherever it is published, i.e. ingredients, method, servings and times, so all three sites can fit into one document shape. This means that Phase 2 will be able to ask questions across all of them, e.g. "which recipes take under 30 minutes?".

The three sites are as follows:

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

There are fewer documents than pages because the list pages are not documents. We store them raw and follow their links, but that's all. On Life & Lemons, another 2 pages were rejected because they contain no ingredients, so they are not really recipes.

**Note that Site B is our own server, not a public site.** Its recipes come from TheMealDB's free API. The server sends an empty page and a script, which then fetches the recipe as JSON and draws it in the browser. A plain HTTP request would see no recipe and no links, so a real browser is needed to scrape it. We chose to do it this way so that the scrape is repeatable and we are allowed to include the data in our export.

Each site has its own limits in `sites.yaml`: the allowed hosts, the depth and the page count. The list pages are at depth 0 and a "next page" link keeps the depth of the page it was found on, so that a long list does not use up the depth limit. The recipes are at depth 1. We store the links found on recipe pages, but we do not follow them.

## 2. Architecture

### 2.1 Containers

Each component runs in its own container, as shown here:

```mermaid
flowchart LR
    U[Browser] --> UI[ui<br/>Streamlit]
    U -->|Swagger| API[api<br/>FastAPI]
    UI --> API
    API --> DB[(db: Postgres 16<br/>queue, seen set, rate limits,<br/>data, search index)]
    W[worker x N<br/>each with its own<br/>robots.txt cache] --> DB
    W --> REAL[Life & Lemons<br/>Wikibooks]
    W --> TS[testserver<br/>Site B, fault pages,<br/>benchmark pages]
    AS[autoscaler<br/>optional] -->|"queue length"| DB
    AS -.->|"starts and stops,<br/>through Docker"| W
```

| Container | Its job |
|---|---|
| `db` | The only thing the other containers share: queue, "seen" set, rate limits, documents and search index |
| `worker` × N | The only component that scrapes. Claims a job, fetches, cleans, saves, repeats. |
| `api` | Login, roles and every read and admin action. Starting a scrape only adds rows to the database. |
| `ui` | Login, dashboard, search and document pages. Talks only to the API, so roles are enforced in one place. |
| `testserver` | Serves Site B, the pages that fail on cue and the benchmark pages |
| `autoscaler` (optional) | Starts and stops workers based on the queue length (see section 6.5). Only runs if you ask for it. |

As you can see, there is no separate container for the queue or the cache. Postgres does both jobs, as we explain in section 5. The only cache outside of Postgres is each worker's copy of the robots.txt rules, which it holds in memory for up to an hour. If a worker is killed, this copy is all that it loses, so the workers remain stateless.

Once you have created `.env` from `.env.example`, one command starts everything:

```
docker compose up -d --build --scale worker=4
```

We did run into one problem with starting everything at once. Each container creates any missing tables when it starts, using `CREATE TABLE IF NOT EXISTS`. It turns out that this is not safe when several containers do it at the same moment on an empty database, as they can all see that a table is missing and all try to create it. When we tested this with simultaneous calls, 35 out of 40 failed. The solution was to take a Postgres advisory lock first, which is basically a mutex inside the database. One container creates the tables while the others wait. With this in place, 0 out of 40 fail.

### 2.2 The life of a URL

A **job** is one URL in one scrape and is stored as a row in the `jobs` table. Let's follow a URL from the moment its link is found on a page (the two circles marked 1 are the same point):

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 25, "rankSpacing": 25}}}%%
flowchart TD
    N[Link found on a page] --> N1{Right host and pattern,<br/>within depth and page<br/>limits, not seen<br/>in this scrape?}
    N1 -- yes --> Q[queued]
    N1 -- no --> IGN[Not queued]
    Q --> A[Worker claims the oldest<br/>job whose host is free,<br/>and books the host's<br/>next slot]
    A --> B{Allowed by<br/>robots.txt?}
    B -- no --> S[skipped]
    B -- "can't be read" --> T
    B -- yes --> F[Fetch: plain HTTP<br/>or browser]
    F --> R{Result}
    R -- "429, 5xx, timeout,<br/>connection error" --> T{Fifth<br/>attempt?}
    T -- no --> W[Wait: Retry-After,<br/>or backoff with jitter]
    W --> Q
    D -. admin retries .-> Q
    R -- 404 or 410 --> RM[removed:<br/>page marked,<br/>versions kept]
    R -- other 4xx --> D
    T -- yes --> D[dead:<br/>dead-letter queue]
    R -- 2xx --> J1((1))
    J2((1)) --> P{Document<br/>URL?}
    P -- no, a list page --> SAVE
    P -- yes --> C[Clean, extract<br/>and validate]
    C -- invalid --> X[Reason recorded] --> SAVE
    C -- valid --> H{Content hash<br/>changed?}
    H -- yes --> NV[New version] --> SAVE
    H -- no --> SAVE[One transaction: raw page,<br/>any version or reason,<br/>new links, job = done]
```

### 2.3 How the workers share the queue

The workers never talk to each other. Everything goes through the `jobs` table, using the following rules:

- **Claiming:** A worker picks the oldest available job with `SELECT … FOR UPDATE SKIP LOCKED`. The database locks the row and any other worker skips over locked rows instead of waiting for them. In this way, two workers never get the same job.
- **Lease:** A claim only lasts for 30 s. If the worker dies, the lease runs out and another worker takes over the job. This counts as another attempt.
- **Ownership:** Only the worker that owns a job can finish it. If a slow worker has had its job taken over, its late result is discarded.
- **The "seen" set:** The database only allows a URL once per scrape (`UNIQUE (scrape_id, url)`), even if two workers find the same link at the same moment. We normalise each URL first, so that the same page always has the same spelling: absolute address, lower-case host, no fragment, no tracking parameters and a sorted query.
- **One clock:** The leases, rate limits and retry times all use the database's clock, so the containers cannot disagree about the time.

### 2.4 The shared rate limit

The `domain_slots` table has one row for each host, which holds the earliest time that the next request may go out. A job can only be claimed once its host's time has passed. When a worker claims a job, it also sets the host's next time to one request interval from now. Both happen in the same transaction, so two workers can never use the same slot. This is equivalent to a token bucket that only holds one token.

This means that the limit holds no matter how many workers are running. Also, a worker never sits around waiting for one host while another host has work ready.

We can check this against our real scrapes, which ran with two workers. The 300 pages of Life & Lemons took 614 s, or 2.05 s per page with a limit of 2 s. The 200 pages of Wikibooks took 217 s, or 1.08 s per page with a limit of 1 s.

If a site answers with 429 or 503, then it is asking us to slow down, so we pause the whole host until the retry time and not just the one job.

### 2.5 API, UI, tests and CI

- **API:** Every endpoint needs a login, except for `/health` and the login itself. Passwords are stored as bcrypt hashes, and logging in returns a signed token that expires after 8 hours. The `viewer` role can only read, while the `admin` role can also start scrapes and manage the dead-letter queue. The Swagger documentation is at `/docs`. Note that the brief's suggested `/crawls` paths are called `/scrapes` here and we added lists of scrapes, workers and sites for the UI to use.
- **Search:** We use the full-text search in Postgres, with a GIN index and highlighted snippets. A match in the title ranks highest, then a match in the ingredients or method, then anywhere else on the page.
- **UI:** There is a dashboard that updates every 5 s, a search page with a site filter and a document page that shows the cleaned content, the source address and the version history.
- **Tests and CI:** The queue and storage tests run against a real Postgres database, not a mock. The cleaning and link tests use saved Wikibooks pages and small hand-written ones, never live sites. On every push, GitHub Actions runs the linter and the tests and then builds all three images.

<img src="images/dashboard.png" alt="UI dashboard" width="460">

<p align="center"><em>The dashboard of the web UI, as an admin sees it</em></p>

## 3. A worker crashes mid-job

Suppose that worker 1 is killed while it is fetching a page. This is what happens:

```mermaid
%%{init: {"sequence": {"mirrorActors": false, "messageMargin": 22, "boxMargin": 6, "noteMargin": 6, "height": 45}}}%%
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

Nothing is lost, because the job's row stays in the database while the worker is dead. Nothing is duplicated either, because a worker saves all of its results in the same transaction that finishes the job. If it dies before the commit, then it leaves nothing behind.

What if a page kills every worker that touches it? We do not want to retry it forever, so after the fifth lost attempt the job goes to the dead-letter queue.

## 4. Data model

The main tables are shown below. We only include the columns that explain the design; the full list is in `scraper/db.py`.

```mermaid
erDiagram
    scrapes ||--o{ jobs : "has"
    scrapes ||--o{ fetches : "produces"
    pages ||--o{ fetches : "has"
    pages ||--o{ document_versions : "has"
    fetches ||--o{ document_versions : "source of"
    document_versions ||--o{ doc_tables : "contains"
    document_versions ||--o{ doc_links : "contains"

    scrapes {
        text site
        text kind "full or incremental"
    }
    jobs {
        text url "unique per scrape"
        text status
        timestamptz lease_until
        int attempts
    }
    pages {
        text url "unique"
        timestamptz removed_at "empty while active"
    }
    fetches {
        int status_code
        timestamptz fetched_at
        text html
        text rejected "why validation failed"
    }
    document_versions {
        int version "1, 2, 3 per page"
        text content_hash
        jsonb blocks
        jsonb recipe
    }
    doc_tables {
        jsonb header
        jsonb rows
    }
    doc_links {
        text url
        text text
    }
```

Three more tables stand on their own: `domain_slots` (the rate limits), `workers` (the last heartbeat of each worker) and `users` (the logins).

Note that the dead-letter queue does not have its own table. It is simply the rows in `jobs` with the status `dead`, as these already hold the URL, the last error and the number of attempts.

### 4.1 From HTML to a document

A page goes through the following steps:

1. **Raw page:** We store the HTML exactly as we received it, along with the status code and the fetch time. There is one row per page per scrape.
2. **Cleaning:** We remove the scripts, styles, menus, headers, footers and forms, plus any clutter that is specific to the site. What remains becomes a list of **blocks** in page order, where each block is a heading (with its level), paragraph, list, table or image. We never flatten the page into one blob of text.
3. **Recipe fields:** We extract the same fields for every site: ingredients, steps, servings, times in minutes, category, cuisine, tags and image address. Life & Lemons makes this easy, because it embeds the fields in each page as JSON-LD, a standard format written for search engines. For Wikibooks and Site B, we get them from the blocks, e.g. the list under the "Ingredients" heading. If something is missing then we leave it empty; we never guess.
4. **Validation:** Pydantic checks the whole document against our schema before it is saved. A document without a title, content or ingredients is rejected and the reason is logged and stored next to the raw page. Note that this still counts as a finished job, not a failure.

Since all three sites share the same recipe fields, they are stored together in the `recipe` column, in the following shape. This is the Pydantic model that checks them:

```python
class Recipe(Strict):
    ingredients: list[Text] = Field(min_length=1)  # required
    steps: list[Text] = []
    servings: str | None = None                    # e.g. "8-10", "1 loaf"
    prep_min: Minutes | None = None
    cook_min: Minutes | None = None
    total_min: Minutes | None = None
    category: str | None = None
    cuisine: str | None = None
    tags: list[str] = []
    image_url: str | None = None
    extra: dict[str, str] = {}                     # only one site has it
```

Only the ingredients are required. `Text` is a string that cannot be empty, `Minutes` is a whole number from 0 upwards, and `Strict` means that an unknown field is an error. The models for the whole document and its blocks are in `scraper/schema.py`.

For our extra content type, we chose **tables**. They are stored as rows and columns, and the column names are kept separately if the table has them. All 197 of the Wikibooks documents contain at least one table.

We also store the **links** in the content area of each version: the target address, the link text and the position on the page. The source page is found through the version.

### 4.2 Versioning

A page only gets a new version when its **content hash** changes. This is a SHA-256 hash of the cleaned title, blocks, recipe fields and links, and it does the same job as a CRC: the same content always gives the same value. We hash the cleaned content and not the raw HTML, because otherwise any change to a script or a menu would create a false version.

Old versions are never changed or deleted. To demonstrate this, we have a page on our test server, the test stew, which we can edit between two scrapes:

| Test stew | Cook time | Meat | Content hash starts with |
|---|---|---|---|
| Version 1 | 60 min | Beef | `6d4a4a55` |
| Version 2 | 45 min | Lamb | `ca0f271f` |

There are two kinds of scrape. A *full* scrape begins at the site's start URLs and follows links, whereas an *incremental* scrape checks every page that we already know about and follows no links. Both only create new versions for the pages that changed.

If a page returns 404 or 410, then we mark it as removed but keep its versions. If the page comes back later, the mark is cleared.

There are also 8 Wikibooks documents and 15 Life & Lemons documents with two or three versions, but we should be honest about where these came from. The sites did not change their pages. Instead, our own cleaning code changed during development, e.g. when we fixed some of the titles, so the cleaned content came out differently on the next scrape. **Only the test stew shows a real edit to a page.**

## 5. Technology choices

Here are our main choices, each with an alternative that we rejected:

| Choice | Rejected alternative | Why |
|---|---|---|
| **Python 3.12** (language) | TypeScript / Node | Python has mature libraries for every part of this project and I'm already familiar with it. Debugging an unfamiliar language under a deadline was the bigger risk. |
| **Postgres as the job queue** | Redis with Celery | See below |
| **Docker Compose** | Kubernetes | Kubernetes manages clusters of machines. This runs on one laptop and Compose already gives one-command start and `--scale`. |
| **Plain SQL with psycopg** | SQLAlchemy and Alembic | The queue depends on exact locking statements. Plain SQL shows them directly, with less to learn. |
| **requests** | httpx with async | Parallelism comes from containers, as the brief requires, and the per-host rate limit is the bottleneck. Async would add complexity for no gain. |
| **Playwright** (headless Chromium) | Selenium | Playwright is simpler to set up and can wait until a page stops making requests |
| **BeautifulSoup with lxml** | Scrapy | Scrapy is a whole framework with its own scheduler, which would compete with our queue |
| **Pydantic** | Database constraints alone | Constraints can't easily check inside the nested blocks and recipe fields, and their messages make poor rejection reasons |
| **FastAPI** | Flask | FastAPI generates the Swagger documentation and checks inputs. Flask needs add-ons for both. |
| **Postgres full-text search** | A search server such as Elasticsearch | Another service to run and keep in step with the database, for a few hundred documents |
| **Streamlit** | React | The UI is plain Python, with no JavaScript build. Function matters more than looks here. |

The most important choice here is **Postgres as the queue** and the deciding reason is the transaction. When a worker finishes a page, it has to save the page, queue the links and mark the job as done. With everything in one database, either all of this happens or none of it does. With Redis and Celery, the queue and the data would be in two separate stores, and a crash between writing to one and writing to the other could leave them disagreeing. Also, the recovery from a dead worker would be hidden away inside a library, whereas here it is a few lines of SQL that we can read and test.

The downside is that every worker depends on the one database. We will see where this starts to matter in section 6.3.

The other choice worth explaining is **the browser**. The pages of Site B are drawn by JavaScript, so we need a real browser to see their content. This comes at a cost: a page takes about 0.7 s to load and Chromium adds 100–150 MB of memory to a worker while it is running. The other two sites send their content as plain HTML, so a simple request is enough for them. This is why the method is set for each site in `sites.yaml`. Only Site B is marked with `render: browser`, and a worker does not start Chromium until it gets its first such job. We still pay for it in the size of the image, which went up from 177 MB to 994 MB.

## 6. Fault tolerance and scaling

### 6.1 Running a job twice is harmless

A worker can die after it has fetched a page but before it has saved it, so any job might run twice. This means that every write has to be **idempotent**, i.e. doing it twice gives the same result as doing it once. For example, setting a job's status to `done` is safe to repeat, whereas adding 1 to a counter of finished jobs is not.

| Write | Why a repeat is harmless |
|---|---|
| Raw page | One row per page per scrape; a repeat overwrites it |
| New version | Made only if the hash differs from the latest version. The page's row is locked meanwhile, so two workers can't both make version 3. |
| Tables&nbsp;and&nbsp;links | Written only together with a new version |
| New jobs | The "seen" set refuses duplicates |
| Finishing&nbsp;the&nbsp;job | Only the current owner can |
| Progress&nbsp;figures | Counted from the jobs, never kept as running totals |

### 6.2 The failure scenarios

We ran all of these on our own test server, never on a real site. When an attempt fails, we retry it after 5, 10, 20 and then 40 s, plus up to 1 s of random jitter so that the retries do not all fire together. If the site sends a `Retry-After` header, then we use that wait instead. The worker itself never sleeps through any of this. The retry time is stored on the job and the worker moves on to other work in the meantime.

| Scenario | What the test server does | Result in the database |
|---|---|---|
| Worker killed mid-job | Answers after 8 s, so `docker kill` lands mid-job | `done` on attempt 2, noted "worker lost (lease expired)". One raw page and one version stored. |
| Network timeout | Waits 15 s on the first two requests (the worker's limit is 10 s), then answers | `done` on attempt 3 |
| Throttling | Answers 429 with `Retry-After: 5` once | `done` on attempt 2. The whole host waits 5 s. |
| Server unavailable | Answers 503 once | `done` on attempt 2 |
| Page that always fails | Always answers 500 | `dead` after 5 attempts, with the error "HTTP 500" |

An admin can retry a dead job from the UI or the API, which resets its number of attempts.

Other 4xx answers, e.g. 403, go to the dead-letter queue straight away, as repeating the request won't help. If our own code hits an unexpected error, then that counts as a failed attempt too, so one odd page cannot keep crashing the workers forever.

### 6.3 Scaling benchmark

We scraped 612 pages from our test server with one, two and four workers. These consist of 12 list pages and 600 recipe pages. The recipe pages are numbered copies of two real Wikibooks pages, about 65 KB each, so that each one costs the worker as much as a real page would. The server waits 0.3 s before every reply to stand in for the network. We chose 0.3 s as a plausible response time; it is not a measurement of a real site. The choice matters, because a longer delay would make the speedup look better and a shorter one would make it look worse. We set the rate limit to 50 requests/s, far more than four workers can reach, so that we measure the workers and not the limit.

Each run started from an empty database with new worker containers. We ran each worker count twice, in the order 1, 2, 4, 1, 2, 4, so that a slow change in the laptop's load would affect them all equally. The laptop has 8 cores, which the workers share with Postgres and the test server. Every run finished all 612 jobs with 0 retries.

| Workers | Runs | Mean time | Pages/min | Speedup | Efficiency |
|---|---|---|---|---|---|
| 1 | 289.0 s, 282.5 s | 285.8 s | 129 | ×1.00 | 100 % |
| 2 | 151.2 s, 156.1 s | 153.6 s | 239 | ×1.86 | 93 % |
| 4 | 80.2 s, 87.9 s | 84.1 s | 438 | ×3.41 | 85 % |

![benchmark chart](images/benchmark.png)

Let's look at where the time goes. A single worker spends about 0.47 s on each page (285.8 s / 612 pages). Of this, 0.3 s is the delay that we built into the test server. We did not time the other 0.17 s directly, but it is everything else: mainly parsing and cleaning the page and saving it to the database. The waiting scales perfectly, because each worker waits for its own reply, but our own work does not quite. With perfect scaling, four workers would take 71 s, whereas we took 84 s.

So where does the speedup stop growing and why? With four workers, it is already falling behind the ideal but it is still growing. We did not run more than four, so we cannot say exactly where it stops. These are the causes that we expect, although we have not measured them one by one:

- **One host slot:** All 612 pages are on the same host, so every claim has to book its slot in the same row of `domain_slots`, even though we never reach the limit of 50 requests/s. If another worker is booking at that moment, or booked less than 20 ms ago, then there is nothing to claim. The worker sleeps for at least 50 ms before it asks again, so that it does not flood the database with queries. This is the price of sharing one rate limit between all of the workers.
- **One database:** Every page costs several round trips and row locks, so with more workers there is more waiting on each other.
- **Shared CPU:** The workers are parsing pages on the same 8 cores that Postgres and the test server are using.
- **Start and end:** Each list page links to the next one, so there is not much work to share out at first. At the end, some of the workers are idle while the last pages finish.

**On a real site, we hit the ceiling much sooner and that ceiling is the rate limit.** At 1 request/s, Wikibooks gives us at most 60 pages per minute, no matter how many workers we have. More workers only help if the pages are spread over many hosts or if the site allows a high rate.

Note that the two runs for each worker count differ by 2–10 %, so we should not read anything into smaller differences than that. The next step would be to run 8 workers and to time the claims and the idle sleeps to see which of the causes above matters most.

### 6.4 A deadlock found by the benchmark

The first time we ran the benchmark with four workers, 166 of the 612 jobs ended up in the dead-letter queue with the error "deadlock detected". It turned out that the workers were blocking each other on the same row in the `scrapes` table. When a worker saves a page, Postgres puts a light lock on the scrape's row, as the saved page refers to it. The worker would then ask for a full lock on that same row (using `FOR UPDATE`) so that it could safely count the scrape's pages. If two workers each held the light lock and each wanted the full one, they would wait for each other forever, until Postgres stepped in and cancelled one of them.

The solution was to use a slightly weaker lock, `FOR NO KEY UPDATE`. The workers still queue their links one at a time, but this lock does not conflict with the light one, so the deadlock no longer occurs. We wrote a test that reproduces the problem with two connections, which failed before the fix and passes now. Then we ran the whole benchmark again from scratch, so the results above are all from after the fix.

We had never noticed this on the real sites, because at one page every 1–2 s, two workers rarely finish at the same moment and the retries would have absorbed any clash. We were basically getting lucky with timing. Even in the bad run, though, no job was lost, as each one was sitting in the dead-letter queue with its error.

### 6.5 Autoscaling (bonus)

Up to now, we have chosen the number of workers by hand with `--scale`. The `autoscaler` container does this for us. It is optional, so you have to ask for it with a Compose profile, which is basically a group of services that stays off by default:

```
docker compose --profile autoscale up -d --build --scale worker=4
```

Every 5 s, it counts the jobs with the status `queued`, which is the same number as the "Queue" on the dashboard. It then follows these rules:

- **How many workers:** We want one worker for every 20 queued jobs, rounded up. There is always at least one worker, so that a new scrape starts straight away, and never more than the number that `--scale` created.
- **Scaling up:** If more workers are needed, they are all started at once.
- **Scaling down:** A worker is only stopped if it has not been needed for 30 s, and we stop one at a time. This is like the hysteresis on a thermostat. Without it, a queue that hovers around a limit would start and stop the same worker over and over again.

**The autoscaler starts and stops containers but never creates or removes them.** With `--scale worker=4`, Compose creates four workers and the autoscaler decides how many of them are running. A stopped container uses no CPU or memory. The alternative was to create new containers through Docker, but then we would have to copy all of the settings that Compose gives a worker and keep the two in step. The downside is that the maximum is fixed until you run Compose again.

We also had to change the worker, because scaling down must not cost us any work. Previously, a worker that was told to stop would die immediately, in the middle of its job. The job was not lost, but it had to wait for its 30 s lease to run out and it used up one of its five attempts. Now, the worker finishes its current job first and then exits, and Docker only kills it if this takes more than 30 s. To check this, we stopped a worker while it was fetching the page that takes 8 s to answer. The worker took another 7 s to exit and the job ended up as `done` on its first attempt. Note that `docker kill` still kills a worker on the spot, so the crash in section 3 works just as before.

We tested the autoscaler with a maximum of four workers, on a separate copy of the system with its own database. In one scrape we used Site B, where the single list page puts 120 recipes into the queue at once:

| Time since start | Queued jobs | Workers running | What happened |
|---|---|---|---|
| 0 s | 1 | 1 | The scrape starts |
| 4 s | 117 | 1 | The list page has been read |
| 9 s | 109 | 4 | Three more workers have been started |
| 60 s | 7 | 4 | The queue is nearly empty, but four workers were needed less than 30 s ago |
| 64 s | 0 | 3 | All 121 jobs are done and the first worker has been stopped |
| 90 s | 0 | 1 | Back to one worker |

In the other scrape we used the 612 benchmark pages. Here, the autoscaler only went up to three workers, because each list page adds about 50 jobs and the workers clear most of them before the next list page is read. The queue kept falling to nearly zero and filling up again, but the three workers kept running throughout, which is what the 30 s rule is for. The scrape took 110 s. This lies between our results for two workers (154 s) and four workers (84 s) in section 6.3, as you would expect. However, this was a single run that started with one worker, so it is only a rough comparison.

In both scrapes, every job finished on its first attempt. The autoscaler also restarts workers that have died: when we killed the only running worker, it was running again within 12 s.

There are two limits that you should know about:

- **The queue length does not know about the rate limit.** Site B allows one page every 0.5 s, so 121 pages take at least 60 s no matter how many workers there are, and our scrape took about 64 s. Four workers were more than it needed. The same would happen with Wikibooks, where a long queue would start all of the workers even though the site only gives us one page per second. This does no harm to the site, because the rate limit is shared, but the extra workers mostly sit idle. A better autoscaler would also look at the request interval of each host in the queue.
- **It needs access to Docker.** The autoscaler controls the workers through Docker's socket, and whoever can use this socket can control every container on the machine. With a normal Docker installation, that is as good as having root access to the laptop. This is why the autoscaler is off by default, has no open ports and is the only container that gets the socket. On a real server, we would put a proxy in between that only allows containers to be listed, started and stopped.

## 7. Compliance

### 7.1 Rules for every site

- **Identification:** Every request carries the User-Agent `OnRampScraperBot/0.1 (+https://github.com/S0l0m4n/distributed-web-scraper)`. The repository serves as the contact address.
- **robots.txt:** We check the URL of each job before fetching it and a forbidden one ends up as `skipped`. If we cannot read robots.txt because of a server or network error, then we fetch nothing and retry the job later. If the site does not have one (4xx), then everything is allowed, as the standard says (RFC 9309).
- **Rate limits:** There is one limit per host, shared by all of the workers (see section 2.4).
- **No bypassing:** We do not go behind logins, paywalls or CAPTCHAs and we do not try to avoid bot detection.

The folder `docs/compliance/` contains dated copies of robots.txt for both of the real sites, as well as the clauses that we quote from all of the terms.

| | Life & Lemons | TheMealDB (Site B's data) | Wikibooks |
|---|---|---|---|
| robots.txt | Everything allowed except `/wp-admin/` | Our own server allows everything | `/w/`, `/api/` and `/wiki/Special:` are among the forbidden paths |
| Terms | Copies for private use only; no re-posting of entire recipes; no commercial use | API content may be copied and modified; their website may not be scraped; credit required | Text under CC BY-SA; automated use must not be disruptive; Wikimedia Robot Policy applies |
| Our rate limit | 1 request per 2 s | 1 page per 0.5 s, on our own server | 1 request per s (the policy asks for an average below 20 per s) |

### 7.2 Life & Lemons

The terms of this site allow copies "for private use only". We only use the pages for this course exercise, and nothing from the site goes into the public repository, i.e. no saved pages, no test data and no export. The export is only given to the instructor, for assessment. This report does not show any recipe from the site either.

### 7.3 TheMealDB

We never scrape TheMealDB's website, as they ask people not to. Instead, we downloaded the 120 recipes once through their official API, in two requests, using the free key that they offer for educational use. We did not copy the photos, and the scraper's browser blocks any requests to other hosts. The source of the recipes is [TheMealDB](https://www.themealdb.com).

### 7.4 Wikibooks and one deviation

There is one place where we do not fully follow the rules. The "next page" link in the list of recipes points to `/w/index.php?title=Category:Recipes&pagefrom=…`, which robots.txt forbids. However, the same list is also served at `/wiki/Category:Recipes?pagefrom=…`, which robots.txt allows, so we rewrite those links and only those. The edit and history links remain blocked.

This respects robots.txt, **but it goes against one rule of the Wikimedia Robot Policy**, which asks bots to use the `/wiki/` addresses with no query parameters. The other way to list a category would be the Action API, but that is also under `/w/` and therefore forbidden by robots.txt. The effect is small, as we only make one such request for every 200 recipes.

The Wikibooks recipes were written by Wikibooks contributors (<https://en.wikibooks.org>) and are licensed under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). We keep the source address of every page we store and the page history at that address lists its authors. The repository contains three unmodified Wikibooks pages as test data, and the benchmark serves numbered copies of two of them.

## 8. Not built and known limits

### 8.1 Not built

- **Conditional requests (`ETag` / `Last-Modified`):** The brief asks for these where a site supports them. Life & Lemons sends neither header, but Wikibooks does send `Last-Modified`. When we tried it by hand, it answered with 304 and 0 bytes instead of about 70 KB. At the moment, we always download the page and compare the content hash, so we still detect every change and only miss out on saving bandwidth with Wikibooks. We ran out of time for this one. It would need two more columns, the request header, a branch in the worker to handle the 304 and tests.
- **Duplicate recipes:** Life & Lemons republishes some of its recipes under a second address. Each address becomes its own document, so you may see near-identical recipes in the search results. We only compare the content hash between versions of the same page, not between different pages.

### 8.2 Known limits

- **Redirects:** A plain request follows redirects by itself. We do not check the address that it lands on against robots.txt and it does not book a slot in the rate limit. The page is stored under the address that we originally asked for.
- **Requests outside the rate limit:** Downloading robots.txt does not book a slot, but this is at most one extra request per worker per host per hour. On Site B, each page also loads its JSON, so the real rate is about two requests per slot. For a public JavaScript site, we would double the interval.
- **Pages that never go quiet:** The browser waits until a page stops making requests. If a site polls its server forever, then the page would time out, so we would need a setting to wait for a particular element instead.
- **The lease is not renewed:** If a job takes longer than 30 s, then another worker takes it over while the first one is still running. The result is still correct, because only the owner can finish the job, but the work is done twice. In practice, a typical job takes far less than 30 s.
- **One database:** If Postgres stops, then so does everything else. The workers exit and Docker keeps restarting them until it is back.
