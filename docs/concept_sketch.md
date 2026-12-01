# Recipe Scraper — Phase 1 Concept Sketch

* **Author:** Sam (S0l0m4n)
* **Date:** 2026-11-30
* **Status:** v5, updated during the build (1 Dec). Where we're heading, not a to-do list
* **Due:** Phase 1 working by 3 Dec 2026, video recorded and submitted 4 Dec 2026
* **Change from v1:** Redis and Dramatiq are removed. Postgres is now the queue, the rate limiter, the "seen" set and the store.
* **Changes from v2 (Q&A on 27–28 Nov):**
  1. The claim query checks the domain's rate-limit slot *before* claiming, so a worker never sleeps waiting for a slow site (4.4, 4.6, 5).
  2. Pagination links keep their depth. Only content links add 1 (5).
  3. Per-site limits table (2). Sitemaps are an optional extra start URL (5).
  4. One active scrape per site, and a rule for when a scrape counts as finished (4.4).
  5. Reclaiming an expired lease counts as an attempt (poison pages), and jobs have a maximum run time (hung workers) (4.4, 6).
  6. A table saying which failures are retried, dead-lettered, removed, skipped or rejected (6).
  7. A common recipe schema shared by all sites, rules for JSON-LD, and selectors in `sites.yaml` (4.9, 4.10).
  8. Redirects, normalization exclusions and a duplicate-content check (5). List pages are not documents (5).
  9. `jobs.host` and a partial index, `fetches.rejection_reason`, and the schema-change policy. No `schema_version` column (7).
  10. The benchmark measures the claim query and notes the ramp-up at scrape start (11). New unit tests (4.14).
* **Changes from v3 (Q&A on 28 Nov):**
  1. The `robots_cache` table is removed. Each worker caches robots.txt in memory for 1 hour, and the fetch books a rate-limit slot (4.3, 4.6, 7, 10). Tables: 12 → 11.
  2. Minimal logging: plain-text Python `logging` to stdout, read with `docker compose logs`. Dated copies of each site's robots.txt in `docs/compliance/` (2, 4.15, 6, 10).
  3. Section 6 wording: what a *version* is, "tables extracted from the page" instead of "Tables", and why `position` is in the link key (6, 7).
* **Changes from v4 (during the build, 1 Dec):**
  1. Wikibooks: its pagination links point to `/w/index.php`, which robots.txt disallows, so URL normalization rewrites them to the allowed `/wiki/` form. `max_depth` is 1, not 2 (2, 5).
  2. URL normalization has no global trailing-slash rule (5).
  3. No `sites` table: `sites.yaml` is the only site configuration. Tables: 11 → 10 (7).
  4. Incremental re-scrape detects change with the content hash first. `ETag`/`Last-Modified` are added if time allows (5).
  5. Life & Lemons is configured only after checking it has enough real recipes (2).
  6. The day-by-day plan moved to `docs/day_plan.md`.

---

## 1. What we are building, in one paragraph

A system that visits recipe web pages, saves exactly what each page returned, strips out the clutter (ads, menus, scripts), and keeps the useful structure (title, headings, ingredient lists, method steps, tables) as separate pieces. It remembers every version of a page when the page changes. The scraping work is shared by several identical **worker** programs, each running in its own container, so that one worker can be killed and another picks up its unfinished job. All coordination between workers goes through one shared **Postgres** database. People use the data through a password-protected web API and a simple web page with a dashboard, a search box and a document view. Phase 2 will add AI question-answering (RAG / GraphRAG) on top of this same data.

---

## 2. Sites

| Site | What it is | How it's fetched | Why it's in the project | Limits we set |
|---|---|---|---|---|
| **A — Life & Lemons** (`life-and-lemons.com`) | A one-person WordPress food blog | Plain HTTP | A real static site full of ads and menus, so the cleaning has real work to do | ~150 recipe pages, 1 request every 2–3 seconds |
| **B — Local JavaScript site** (our test server, filled from TheMealDB's API) | A small site we run ourselves, where each page builds itself in the browser | Headless browser (Playwright) | Proves the browser path works. The instructor allows skipping a real site B. TheMealDB's terms allow copying content returned by its API | 20 recipes at first, 100+ if site B must count fully |
| **C — Wikibooks Cookbook** (`en.wikibooks.org`) | An open-licence (CC BY-SA) wiki cookbook | Plain HTTP | Real numbered pagination: category pages list 200 recipes at a time, 3,800+ recipes in total | ~600 pages, 1 request per second |

Compliance rules that apply to every site:
- Check robots.txt before every request.
- Save a dated copy of each site's robots.txt (and the terms page checked) in `docs/compliance/`, for the report's compliance section.
- Send a descriptive User-Agent with a contact address: `OnRampScraperBot/0.1 (+https://github.com/S0l0m4n/distributed-web-scraper)`.
- Wikibooks' category "next page" links point to `/w/index.php?title=Category:Recipes&pagefrom=…`, and its robots.txt disallows `/w/` for all bots. The same listing is served at `/wiki/Category:Recipes?pagefrom=…`, which robots.txt allows, so URL normalization rewrites the link before it's queued. Only links with exactly `title` and `pagefrom` are rewritten; edit and history links stay under `/w/` and stay blocked. This keeps to robots.txt's rules as written. The report and the email to the instructor say so openly. It costs about 20 list-page requests at 1 per second.
- Never log in to anything. Mealie's demo is not used unless its recipes are public without a login.
- The exported data stays private: it goes to the instructor, not into a public repo. Life & Lemons allows copies for private use only.
- Credit Wikibooks (CC BY-SA) and TheMealDB in the README and the report.
- The benchmark and the failure demos use only the local test server, never a real site.

**Open items:**
- Get the instructor's "site B is optional" in writing, and quote it in the report.
- Life & Lemons: check (robots.txt and sitemap, no scraping) that it has enough real recipes (~130+) for 100 valid documents. If not, pick another site A before the cleaning step.

**Per-site limits** (defaults in `sites.yaml`; an admin can override `max_pages` when starting a scrape):

| Site | `max_pages` | `max_depth` | Rate | Rough scrape time |
|---|---|---|---|---|
| A — Life & Lemons | 200 | 2 | 1 request every 2.5 s | ~8 min |
| B — local JavaScript site | 150 | 2 | 5 requests per second | ~1 min, slower with the browser |
| C — Wikibooks | 600 | 1 | 1 request per second | ~10 min |
| Benchmark (test server) | 600 | 2 | high, not the bottleneck | depends on worker count |

`max_pages` counts every job in the scrape, list pages included. It's a chosen limit, not a system limit: raising it to 4,000 would scrape all of Wikibooks, just more slowly. At any moment only as many jobs run as there are workers. The rest wait as `queued`.

Wikibooks uses `max_depth` 1. Its recipe pages link to ingredient and technique pages (`Cookbook:Flour`), which are also `Cookbook:` URLs. At depth 2 those links would fill `max_pages` before the later category pages are reached. At depth 1, every list page is at depth 0 (pagination keeps its depth), every recipe is at depth 1, and links found on recipe pages aren't followed. A 600-page scrape is then about 3 list pages and 597 recipes.

---

## 3. The big picture

```mermaid
flowchart LR
    subgraph Users
      B[Browser: you / marker]
    end
    subgraph Docker Compose on the laptop
      UI[ui container<br/>Streamlit, Python]
      API[api container<br/>FastAPI, Python]
      PG[(postgres container<br/>job queue + rate limits + all data + search index)]
      W1[worker 1]
      W2[worker 2]
      Wn[worker N<br/>same image, scaled with --scale]
      TS[testserver container<br/>site B + fault injection]
      M[migrate container<br/>creates tables, then exits]
      AS[autoscaler container<br/>bonus, built last]
    end
    subgraph Internet
      SA[Life & Lemons]
      SC[Wikibooks]
    end
    B --> UI --> API --> PG
    W1 & W2 & Wn --> PG
    W1 & W2 & Wn --> SA & SC & TS
    M --> PG
    AS --> PG
```

Reading the diagram:
- **You** only talk to the **ui**, and the ui only talks to the **api**. That way the login and the admin/viewer roles are enforced in one place.
- The **api** never fetches web pages. When an admin starts a scrape, the api inserts the first jobs (the site's start URLs) into the `jobs` table and returns immediately.
- **Workers** are the only things that fetch pages. Each one repeatedly claims a job from the `jobs` table, fetches the page, processes it, and in one database transaction stores the results, adds newly found links as new jobs, and marks its job done.
- **postgres** is the only thing the containers share. It holds the queue, the per-domain rate limits, the list of known URLs, every stored page and version, and the search index.
- The **testserver** plays site B and also misbehaves on request (slow replies, errors, throttling), which drives the failure demos and the benchmark.

---

## 4. The technologies, explained

Each entry covers what it is, why the project needs it, the embedded comparison where one helps, and the alternative we rejected (the report must name one alternative for each main choice).

### 4.1 Python 3.12 — the only programming language for our own code
- **What:** the language for every component we write: workers, api, ui, test server and tests.
- **Why:** you can read it and debug it during the demo. Phase 2 (RAG/GraphRAG) has its strongest libraries in Python. Using one language everywhere means one set of tools, one linter, one test runner.
- **Rejected alternative:** TypeScript/Node. It has first-class Playwright and BullMQ, but it would mean a language you can't debug under time pressure, and no reuse benefit, since the JS final project is unrelated.
- **Small exceptions:** SQL (the queue and rate limiter are a few SQL statements), a few lines of JavaScript in site B's pages (they *must* be JavaScript, that's the point), and YAML for configuration files.

### 4.2 Docker and Docker Compose — packaging and starting everything
- **What a container is:** a packaged program plus everything it needs (Python version, libraries, the Chromium browser), running isolated from the other programs on your machine. *Embedded comparison:* a container image is like a firmware image. It's built once, it's identical everywhere, and you flash and run it without caring what else is on the machine.
- **What Compose is:** a single file, `docker-compose.yml`, that lists every container, its settings and how they connect. `docker compose up` starts them all. `docker compose up --scale worker=4` starts four copies of the worker.
- **Why:** the brief requires one container per component, a one-command start, and scaling workers with `--scale`.
- **Rejected alternative:** Kubernetes. It's built for clusters of many machines, and it's far too much setup for one laptop and one week.

### 4.3 PostgreSQL — the one shared store
- **What:** a relational (table-based) database, run as a container. You already know SQL, and this is where you'll use it.
- **What it does for us**, the job of every shared thing in the system:
  1. **The job queue**: the `jobs` table (section 4.4).
  2. **The per-domain rate limiter**: the `domain_slots` table (section 4.6).
  3. **The "seen" set**: the `jobs` table is unique on `(scrape_id, url)`, so queueing a URL that's already known in this scrape does nothing.
  4. **Worker heartbeats**: the `workers` table. Each worker updates its row every few seconds, and the dashboard counts rows updated in the last 15 seconds to show active workers.
  5. *(robots.txt is not stored in Postgres: each worker keeps its own short-lived copy in memory, see 4.6.)*
  6. **All the data**: raw pages, cleaned versions, tables, links, the dead-letter queue, users.
  7. **Full-text search**: a `tsvector` column holds each document's words in a searchable form, a **GIN index** makes keyword search fast, and `ts_headline` produces snippets with the matching words highlighted. That meets "a real full-text index (not `LIKE '%term%'`)" without another container.
- **Why one store is enough here:** at most 8 workers send a handful of small queries per second each. Postgres handles thousands per second on a laptop.
- **Why one store is simpler than two:** a worker can store a new version, queue the links it found, and mark its job done in **one transaction**. Either all of that happens or none of it does. *Embedded comparison:* writing a whole configuration block with a CRC so that a power cut leaves either the old block or the new one, never half of each.
- **One clock:** every timing decision (lease expiry, rate-limit slots, retry times) uses the database's `now()`, so containers whose clocks drift slightly can't disagree.
- **Python tools on top:** **psycopg** (the Python driver that sends SQL to Postgres), **SQLAlchemy** (a library to describe tables and run queries from Python), and **Alembic** (versioned scripts that create and change tables, run by the `migrate` container at start-up).
- **Phase 2:** the `pgvector` extension adds vector search for RAG embeddings to this same database.
- **Rejected alternative:** Redis as a separate queue, rate limiter and seen set, used through Dramatiq (version 1 of this sketch). It adds a component to configure and persist, and a crash between Redis and Postgres can leave the two disagreeing (job marked done but data not saved, or the reverse). Its dead-worker recovery is also behaviour inside a library that we'd have to trust rather than show.

### 4.4 The job queue — a Postgres table with leases
- **What a job queue is:** a to-do list shared by all workers. Starting a scrape, or finding a new link, adds a job ("fetch this URL for scrape 7 at depth 2"), and any free worker takes it. *Embedded comparison:* an RTOS message queue between tasks, except the tasks run in different containers, and the queue survives a task crashing.
- **Our implementation:** a `jobs` table plus about 150–200 lines of Python and SQL in `scraper/queue.py`.
- **Where jobs come from:** starting a scrape inserts one job per start URL, at depth 0. Every finished job inserts its links as new jobs. These are plain rows with no timing (`run_after` defaults to now), and `ON CONFLICT (scrape_id, url) DO NOTHING` drops URLs already in the scrape:
  ```sql
  INSERT INTO jobs (scrape_id, site, host, url, depth, status)
  VALUES (7, 'wikibooks', 'en.wikibooks.org', 'https://en.wikibooks.org/wiki/Cookbook:Baked_Penne', 1, 'queued')
  ON CONFLICT (scrape_id, url) DO NOTHING;
  ```
- **Claiming a job (rate limit included):** in one transaction, a worker finds the oldest job that is due **and whose domain may be contacted right now**. It locks the job with `FOR UPDATE SKIP LOCKED`, books the domain's time slot (section 4.6), and marks the job `running`, owned by this worker, with `lease_until = now() + 30 s`:
  ```sql
  SELECT j.id FROM jobs j
  JOIN domain_slots d ON d.host = j.host
  WHERE ((j.status = 'queued' AND j.run_after <= now())
         OR (j.status = 'running' AND j.lease_until < now()))
    AND d.next_slot_at <= now()
  ORDER BY j.run_after, j.id
  LIMIT 1
  FOR UPDATE OF j SKIP LOCKED;
  -- same transaction: UPDATE domain_slots (book the slot), UPDATE jobs (owner, lease)
  ```
  *Embedded comparison:* `SKIP LOCKED` is a try-lock on each row. Each worker takes the first row nobody else holds and skips the held ones, so two workers never get the same job and nobody waits. Checking the slot *before* claiming matters. If workers claimed first and then waited for a slot, all of them could end up asleep waiting for the slowest site while other sites' jobs starve (head-of-line blocking). With the check inside the claim, a worker that can't contact Life & Lemons yet takes a Wikibooks job instead.
- **Cost:** a partial index holding only queued jobs keeps the claim well under a millisecond at our sizes (a few thousand rows at most):
  ```sql
  CREATE INDEX jobs_ready ON jobs (run_after, id) WHERE status = 'queued';
  ```
- **The lease is a watchdog:** while working on a job, the worker renews `lease_until` every 10 seconds. A worker killed with `docker kill` stops renewing, its lease expires within 30 seconds, and the next worker that looks for work reclaims the job. Nothing is lost.
- **Reclaiming counts as an attempt:** when a job is claimed because its lease expired, `attempts` goes up by 1 and `last_error` becomes `worker lost (lease expired)`. A page that crashes every worker that touches it (a "poison" page: a parser bug, or Chromium running out of memory) therefore reaches the dead-letter queue after N tries, instead of being reclaimed forever. A single `docker kill` only adds one attempt, so the demo job still finishes normally.
- **Maximum job time:** the background thread stops renewing the lease once a job has run longer than 2 minutes, well above our fetch timeouts. A worker stuck in an infinite loop then loses the job to another worker, and the stuck worker aborts that job itself.
- **Finishing a job:** in the same transaction as the data writes, the job is set to `done` (or `skipped`, or `removed`). The statement only matches if this worker still owns the job, so a slow worker whose lease ran out can't overwrite the result of the worker that took over.
- **Retrying:** for a temporary failure (429, 503, timeout, connection error), the job goes back to `queued`, with `attempts + 1`, the error text, and `run_after = now() + delay`.
- **Dead-letter queue:** after N attempts (for example 5), the job is set to `dead` instead. See section 4.7.
- **One active scrape per site:** `POST /scrapes` is refused with a clear message while that site already has a running scrape. Two overlapping scrapes of one site would fetch every page twice. Scrapes of *different* sites can run at the same time. Their jobs share the table, and workers take whichever is due.
- **When a scrape is finished:** when it has no `queued` or `running` jobs left. The worker that finishes a job checks this in the same transaction. If it was the last one, it sets the scrape to `finished` and records `finished_at`.
- **One job at a time per container:** each worker runs a simple loop (claim, process, finish) on its main thread. A small background thread only renews the lease and the heartbeat. The brief says threads or processes inside one container don't count as distributed workers, so scaling happens only by adding containers, which also keeps the benchmark honest.
- **Idle workers poll:** when no job is due, a worker sleeps about 0.5 seconds and asks again. That's about 16 small queries per second at 8 workers, which is negligible.
- **Fallback if our own code fights us:** **Procrastinate**, an existing Python job-queue library that uses this same Postgres pattern.
- **Rejected alternative:** Celery or Dramatiq on Redis, for the reasons in 4.3.

### 4.5 The two fetchers — plain HTTP (httpx) and headless browser (Playwright)
- **What "fetching" means:** asking a web server for a page (an HTTP GET request) and getting back a status code (200 = OK, 304 = not modified, 404 = not found, 429 = too many requests, 503 = unavailable), headers (metadata) and a body (the HTML text).
- **The HTTP fetcher (httpx):** a Python library that sends the request and returns the HTML exactly as the server sent it. It's fast and cheap: a few milliseconds of CPU and almost no memory. It's used for sites A and C.
- **Why a browser is sometimes needed:** some sites send an almost empty HTML page plus JavaScript code. The page's content only exists after a browser runs that code. A plain fetch sees only "Loading…".
- **The browser fetcher (Playwright):** a library that controls a real Chromium browser with no window (that's what "headless" means). It loads the page, runs its JavaScript, waits until a chosen element appears (for example the recipe title), then hands us the finished HTML. It costs about 300–500 MB of RAM per open browser and much more CPU, which is why the brief says not to use it for every page.
- **How the choice is made:** in configuration. Each site in `sites.yaml` says `fetcher: http` or `fetcher: browser`. A worker starts its browser only the first time it gets a browser job, then reuses it.
- **Rejected alternative for the browser:** Selenium. It's older and slower to set up, and it has no built-in "wait until this element appears", which we would have to write ourselves.

### 4.6 Politeness: robots.txt, the shared rate limiter, backoff
- **robots.txt check:** before every request, the worker asks Python's built-in `urllib.robotparser` whether our User-Agent may fetch that path. Each worker keeps each host's robots.txt in memory for up to 1 hour, then fetches it again, so sites that change their rules are respected. Fetching robots.txt is a request to the site like any other, so it books a slot in `domain_slots` first. With 4 workers and 3 real hosts that's at most about 12 small extra requests per hour. The in-memory copy is only a cache, so a killed worker loses nothing that can't be fetched again, and workers stay stateless. If robots.txt sets `scrape-delay`, it overrides our configured rate when it is slower.
- **Shared rate limiter (time-slot booking):** each domain has one row in `domain_slots` holding `interval_sec` (the minimum gap between requests) and `next_slot_at` (the earliest moment the next request may go out). Rows are created from `sites.yaml` at start-up.
  - The claim query (4.4) only considers jobs whose domain has `next_slot_at <= now()`. In the same transaction, it books the slot: `UPDATE domain_slots SET next_slot_at = now() + interval_sec WHERE host = …`. The worker then fetches straight away. No worker ever sleeps waiting for a slot. If no domain is free, the worker does its normal half-second idle sleep and asks again.
  - The slot belongs only to the domain. It's never copied onto jobs. Jobs say *what* to fetch, and `domain_slots` says *when* each site may next be contacted. They meet only at claim time. *Embedded comparison:* jobs are frames in a transmit buffer, and `domain_slots` is the bus arbiter.
  - Postgres locks the `domain_slots` row while one transaction updates it. A second worker trying the same domain waits a few milliseconds, then sees the new `next_slot_at` and picks a different job. So two workers can never book the same slot. With 8 workers and a limit of 1 request per second, requests go out at most once per second in total.
  - This works like a token bucket with a capacity of one token. The brief's token bucket is only an example, and the report says why this simpler form meets the requirement.
  - *Embedded comparison:* time-division scheduling on a shared bus. Each node books the next free slot and transmits only when its slot arrives.
- **Exponential backoff with jitter:** when a request fails with 429, 503 or a connection error, wait before retrying, and double the wait each time (1 s, 2 s, 4 s, 8 s…), plus a small random amount ("jitter") so that retries don't all fire at the same moment. If the server sends a `Retry-After` header ("try again in 30 seconds"), we wait that long instead. The wait is stored as the job's `run_after`, so the worker is free to do other jobs while it waits.

### 4.7 Dead-letter queue (DLQ) — the fault log
- **What:** where jobs go when they have failed every attempt. *Embedded comparison:* a persistent fault log that a technician reads and clears later.
- **Our design:** a job that runs out of attempts gets `status = 'dead'` in the `jobs` table. It keeps its URL, `last_error` and `attempts`, exactly the fields the brief asks for. The api lists these rows (`GET /dlq`). An admin retry (`POST /dlq/:id/retry`) sets the job back to `queued` with its attempts reset, and records when it was retried.

### 4.8 Parsing and cleaning — BeautifulSoup with lxml
- **What HTML parsing is:** HTML is a tree of nested elements (`<article>` contains `<h2>` and `<ul>`, which contains `<li>`, and so on). A parser turns the text into that tree, so code can say "find every `<li>` inside the ingredients list". The brief forbids regex for this.
- **BeautifulSoup + lxml:** BeautifulSoup is the friendly API on top, lxml is the fast parser underneath.
- **Cleaning steps:**
  1. Delete `<script>`, `<style>`, `<nav>`, `<footer>`, `<aside>`, iframes, and elements whose class or id matches ad and share-button patterns (configured per site).
  2. Find the main content area (configured per site, for example `article .entry-content` on WordPress, or `#mw-content-text` on Wikibooks).
  3. Walk it in order and emit **blocks**: `heading` (with level 1–6), `paragraph`, `list` (ordered or unordered, with items), `table` (header plus rows), `image` (alt text and URL only).
  4. Extract **site-specific fields** into the common recipe schema (4.10): first from schema.org `Recipe` JSON-LD, and if that's missing, with CSS selectors (for example Wikibooks' infobox: category, servings, time, difficulty).
- **The content blocks always come from the visible HTML.** JSON-LD only fills in the structured fields. If the two disagree (a blogger edited the text but the plugin's data is stale), the page text is what users and search see.

**JSON-LD, explained:** a block of JSON that many sites put inside `<script type="application/ld+json">` for search engines. It uses the shared **schema.org** vocabulary, where a `Recipe` has `recipeIngredient`, `recipeYield`, `prepTime`, `recipeInstructions`, `recipeCuisine` and so on. Recipe plugins (common on WordPress) write it automatically, so that Google can show recipe cards. Reading it is ordinary JSON parsing, which is within the brief's "no LLM extraction" rule. The catches:
- Not every site has it. Wikibooks almost certainly doesn't, so it uses selectors.
- Times are ISO 8601 durations (`PT1H15M` = 75 minutes) and need converting. Instructions may be strings or `HowToStep` objects. SEO plugins such as Yoast wrap everything in an `@graph` list, so the extractor searches inside it.
- Site B (our own pages) leaves JSON-LD out, so the fields are extracted with selectors after Playwright renders the page, which exercises the browser path fully.

**CSS selectors, explained:** short patterns that pick elements out of the HTML tree, using CSS syntax. `.servings` means "elements with class `servings`", `#recipe-42` means "the element with id `recipe-42`", and `.ingredients li` means "every `<li>` inside `.ingredients`". In BeautifulSoup: `soup.select(".ingredients li")`. *Embedded comparison:* a device-tree path or `compatible` match rather than a fixed byte offset. Each site's selectors live in `sites.yaml`. The class names below are illustrative; the real ones come from inspecting saved pages on day 2.
```yaml
life-and-lemons:
  content: "article .entry-content"
  remove: ["nav", "footer", "aside", ".sharedaddy", "[class*='advert']"]
  document_urls: "^https://life-and-lemons\\.com/[^/]+/$"
  fields:
    ingredients: ".wprm-recipe-ingredient"
    servings: ".wprm-recipe-servings"
wikibooks:
  content: "#mw-content-text"
  remove: [".navbox", ".mw-editsection", "#toc"]
  pagination_links: "Category:Recipes.*pagefrom="
  document_urls: "/wiki/Cookbook:"
  fields:
    servings: "table.infobox tr:has(th:-soup-contains('Servings')) td"
```
Selectors depend on how a site is built today. Unit tests on saved pages prove they work, and schema validation on live pages catches breakage: if a selector stops matching, ingredients come back empty, the document is rejected, and the logged reason names the site and field.

### 4.9 Pydantic — checking every document before it's stored
- **What:** a Python library where you declare the shape of a record ("title is a non-empty string, blocks is a list with at least one item, version is an integer ≥ 1…"), and it checks data against that shape. *Embedded comparison:* validating a received frame's length, checksum and field ranges before acting on it.
- **Why:** the brief requires schema validation. Invalid documents are rejected and the reason is logged, for example "rejected: no title found". The raw fetch is still stored, with the reason in `fetches.rejection_reason`.

### 4.10 The common recipe schema — one shape for all sites
Fields are decided up front, not added as pages are parsed. Schema validation needs a fixed shape, and Phase 2 needs every site to use the same names and units ("recipes under 30 minutes across all three sites" only works if all three store `total_time_min` in minutes). Every site's extractor fills in the same Pydantic model, which is stored in `document_versions.site_fields`:

| Field | Type | Typical source |
|---|---|---|
| `ingredients` | list of text lines (**required**) | JSON-LD `recipeIngredient`, or the ingredients `<ul>` |
| `servings` | text ("4", "8–10") | JSON-LD `recipeYield`, Wikibooks infobox |
| `prep_time_min`, `cook_time_min`, `total_time_min` | whole minutes | JSON-LD durations, infobox text |
| `category` | text | JSON-LD, Wikibooks category, TheMealDB category |
| `cuisine` | text | JSON-LD, TheMealDB area |
| `tags` | list of text | site tags |
| `image_url` | URL | JSON-LD, main image |
| `extra` | free-form dictionary | anything only one site has: Wikibooks `difficulty`, TheMealDB `youtube_url` |

Missing optional data is stored as empty, never guessed. A field first put in `extra` that turns out to be common becomes a proper field by a deliberate change (see "Changing the schema" in section 7).

**JSONB, explained:** a Postgres column type that stores JSON (nested lists and key-value pairs) in a parsed binary form, so queries can look inside it (`WHERE site_fields->>'cuisine' = 'Italian'`) and indexes can cover it. We use it for `blocks` and `site_fields` because their shape varies from page to page. The database doesn't enforce what's inside a JSONB value. Pydantic does that before saving. *Embedded comparison:* a TLV-encoded record the database can still decode and search.

### 4.11 FastAPI — the web API
- **What an API is here:** a program that answers HTTP requests with JSON data instead of web pages, for example `GET /documents/42` returns document 42.
- **What FastAPI is:** a Python framework for writing APIs. You write ordinary functions with type hints, and it generates the **OpenAPI/Swagger** documentation automatically: a web page at `/docs` that lists every endpoint and lets you try them. The brief requires this documentation.
- **Login and roles:** `POST /auth/login` with username and password returns a **JWT**, a signed token that says "this is sam, role admin, valid until 18:00". Every other request sends the token, and the api checks the signature and the role. Passwords are stored only as salted hashes (argon2). Two users, `admin` and `viewer`, are created at start-up from values in `.env`, with a `.env.example` committed instead of real secrets.
- **Rejected alternative:** Flask. It's simpler, but it doesn't generate OpenAPI documentation or validate inputs automatically, so we'd add plugins for both.

### 4.12 Streamlit — the web UI
- **What:** a Python library that builds interactive web pages from a Python script: `st.text_input`, `st.table`, `st.button`, and so on. No HTML, CSS or JavaScript to write.
- **Why:** the brief grades function, not looks (5 points), and you're not a frontend developer. Streamlit can refresh the dashboard every few seconds, which meets "live updates (polling is fine)".
- **How it connects:** the ui container calls the api over HTTP with the user's token, exactly like any other client, so roles are enforced by the api, not by the ui. Admin-only buttons (start scrape, retry DLQ job) are hidden for viewers, and the api refuses them anyway.
- **Rejected alternative:** React. It's the industry standard, but it means JavaScript/TypeScript, a build pipeline, and frontend skills you don't have, all for 5 points.

### 4.13 The test server — a misbehaving site we control
- **What:** a small FastAPI app in its own container that plays several roles:
  1. **Site B:** JavaScript-rendered recipe pages and list pages, with data seeded once from TheMealDB's official API.
  2. **Fault injection:** URLs that respond slowly, return 429 with `Retry-After`, return 503, drop the connection, or always fail. These are switched on per URL or by query parameter.
  3. **Versioning demo:** an admin endpoint to edit a page's content between two scrapes, so a page gets a second version on demand.
  4. **Benchmark site:** 500+ generated pages with a configurable delay per response (to imitate network time) and a high rate limit.

### 4.14 Quality tools — pytest, ruff, GitHub Actions
- **pytest:** runs the unit tests. The brief requires tests for URL normalization, robots.txt checks, change detection and HTML cleaning, using saved HTML files in `tests/fixtures/`, never live sites. We add tests that run against a throwaway Postgres container:
  - the queue: claim, lease expiry, reclaim counts as an attempt, retry with `run_after`, dead-letter after N attempts, finishing only while still the owner;
  - the rate limiter: a domain whose slot isn't free is never claimed, and two workers can't book the same slot;
  - extraction per site on saved pages (for example "Baked Penne → servings 4, total 60 minutes, 9 ingredients"), and duration conversion (`PT1H15M` → 75).
- **ruff:** a linter. It checks code style and catches common mistakes in seconds.
- **GitHub Actions (CI, "continuous integration"):** on every push, GitHub runs ruff, then pytest (with a Postgres service container for the queue tests), then builds every container image. A red cross on a commit means something broke.

### 4.15 Logging — kept minimal
- **What:** every component uses Python's standard `logging` module and prints plain-text lines to stdout (its terminal output). For example: `worker-2 job 1042: 429 from testserver, Retry-After 5 s, retry at 10:14:08 (attempt 2/5)`.
- **Where it goes:** Docker captures each container's output automatically. Read it with `docker compose logs worker` (all workers), `docker compose logs -f api` (follow live) or `docker logs recipe-scraper-worker-2` (one container). *Embedded comparison:* a UART debug console per board, with Docker recording every console.
- **What's logged:** worker start and stop, robots.txt fetched or blocking a URL, retries (wait time and whether `Retry-After` was used), lease reclaims, schema rejections, and unexpected exceptions with their stack traces.
- **What is not only logged:** anything the UI or API must show (job status, attempts, `last_error`, `rejection_reason`, scrape progress) lives in Postgres. Logs are for debugging and for showing retries and recovery in the video.
- **Deliberately left out:** JSON log format, log rotation settings, and log servers (Loki, ELK). Add them only if a real problem shows up.
- **One thing to remember:** `docker compose down` deletes the containers and their logs. Use `docker compose stop`, or save the output with `docker compose logs > run.log` first, when a run's logs are needed for the report.

### 4.16 Autoscaler — the bonus, built last
- **What:** a tiny container that checks the queue length (`count(*)` of due `queued` jobs) every 10 seconds. If many jobs are waiting, it starts more worker containers (up to 8). If the queue is empty, it removes extras (down to 1). It controls Docker through the Docker socket.
- **Caveat for the report:** giving a container access to the Docker socket means it can control every container on the machine. That's acceptable on a coursework laptop, not in production.

---

## 5. What one worker does with one job (the life of a URL)

A **job** is one URL in one scrape: "fetch this page, process it, store the results, and queue any new links it contains". It's a row in `jobs`: `{id, scrape_id, site, host, url, depth, status, attempts, run_after, lease_until, worker_id, last_error}`. We don't build a list of URLs in advance. A scrape starts with the site's start URLs, and the list grows as workers read pages, like a breadth-first walk of a tree whose nodes you can only discover by visiting their parent. Each scrape has a short ramp-up while only the first page is being fetched.

```mermaid
flowchart TD
    A[Claim: oldest due job whose domain slot is free<br/>FOR UPDATE SKIP LOCKED, book the slot, take a 30 s lease] --> B{Allowed by robots.txt?}
    B -- no --> X1[Finish job as 'skipped: robots']
    B -- yes --> D[Fetch now: http or browser<br/>send If-None-Match / If-Modified-Since<br/>if we have them]
    D --> E{Result?}
    E -- 304 Not Modified --> X2[Finish job: no change<br/>update 'last checked']
    E -- 429 / 503 / timeout / connection error --> F{Attempts left?}
    F -- yes --> G[Set job back to 'queued'<br/>run_after = Retry-After, or backoff + jitter]
    F -- no --> H[Set job to 'dead' with last error = DLQ]
    E -- 404 / 410 --> X3[Mark page 'removed', keep old versions<br/>finish job]
    E -- 200 OK --> P{Document URL?<br/>per sites.yaml}
    P -- no: list page --> Q[ONE TRANSACTION:<br/>save raw fetch, insert child jobs,<br/>mark job 'done']
    P -- yes --> I[Clean HTML into blocks<br/>extract site fields, tables, links]
    I --> J{Valid per schema?}
    J -- no --> X4[Save raw fetch with rejection_reason<br/>finish job]
    J -- yes --> K[Hash the cleaned content]
    K --> L[ONE TRANSACTION:<br/>save raw fetch<br/>new version if hash changed, with tables and links<br/>insert child jobs for links in limits<br/>mark this job 'done', close scrape if last]
```

Points worth noticing:
- **The lease is renewed in the background** while the job runs, up to the 2-minute maximum.
- **List pages are not documents.** A Wikibooks category page ("recipes 201–400") is a job: its raw HTML is stored and its links are followed, which is how pagination gets scraped. But only URLs matching the site's `document_urls` pattern are cleaned into documents and indexed for search.
- **Scrape limits:** a link becomes a child job only if it's on the same domain, matches the site's allowed URL patterns, stays within `max_depth`, and the scrape hasn't reached `max_pages`. All of this is checked inside the same transaction that inserts the child jobs.
- **Pagination links keep their depth.** If every link added 1, the Wikibooks category chain (page 1 → 2 → … → 20) would hit `max_depth = 2` at page 3. So `sites.yaml` marks pagination links by pattern (for example `Category:Recipes?pagefrom=…`). Those keep the depth of the page they were found on, and only content links add 1. Depth then means "steps away from the list pages", which stops the scraper wandering from recipe to recipe. Wikibooks uses `max_depth` 1, so links found on recipe pages aren't followed at all (section 2).
- **Sitemaps are optional.** A site's `sitemap.xml` can be added as an extra start URL (useful for WordPress sites like Life & Lemons), but link-following alone is enough, and keeps all sites working the same way.
- **No duplicate jobs, even when pages are heavily cross-linked:**
  1. **The database refuses them.** `(scrape_id, url)` is unique and child jobs use `ON CONFLICT DO NOTHING`, so if 50 recipes link to "Pancakes", one job is created. This holds even when two workers insert the same URL at the same instant. It also stops loops (A → B → A) and stops cross-linking from inflating `max_pages`.
  2. **URL normalization** runs before a URL is inserted, so the same page has one spelling. It lower-cases the host, removes `#fragments`, removes tracking parameters (`utm_*`, `fbclid`, …), sorts the remaining query parameters, and turns an empty path into `/`. Trailing slashes are otherwise left alone: WordPress URLs end in `/` and MediaWiki URLs don't, so adding or removing one would point at a different page. A MediaWiki rule rewrites Wikibooks' `/w/index.php?title=…&pagefrom=…` pagination links (only those with exactly `title` and `pagefrom`) to `/wiki/…?pagefrom=…` (section 2). Per-site exclusion patterns skip variants by design: WordPress `?replytocom=`, `/print/`, `?amp` and `/feed/` URLs.
  3. **Redirects:** the fetcher follows them and stores the page under its *final* normalized URL (for example Wikibooks `Cookbook:Pancake` → `Cookbook:Pancakes`), and `pages.url` is unique. So both jobs update one page.
  4. **A duplicate check after each site's first real scrape** lists URLs that share a content hash. Any variant we missed becomes a new normalization rule and a new unit test. Pages with identical content are logged, not merged automatically.
- **The hash covers the cleaned content, not the raw HTML.** Raw HTML on a site like Life & Lemons changes on every request (ads, timestamps, security tokens). Hashing it would create a "new version" every scrape. Hashing the cleaned blocks means only real content changes count.
- **Full vs incremental scrape:** a *full* scrape starts from the site's start URLs and follows links. An *incremental* scrape inserts a job for every page already known for that site, sending `ETag`/`Last-Modified` so unchanged pages come back as 304 with no body. When a site doesn't support those headers, the content hash catches "no change" instead. Build order: the content hash first, since it works on every site. `ETag`/`Last-Modified` are added if time allows.

---

## 6. Surviving failure: idempotency and crash recovery

### Idempotency, in plain terms
A job may run more than once, for example if a worker is killed after fetching but before committing. Running a job twice must leave the database exactly as running it once. *Embedded comparison:* writing a register to a value (`REG = 5`) is idempotent; incrementing it (`REG++`) is not. Every write we do must be of the "set" kind.

**What a version is.** A *version* is a snapshot of a page's cleaned content at one moment: its title, blocks, recipe fields and content hash. Each version is one row in `document_versions`. A page gets a new version only when its cleaned content has changed since the latest one. Old versions are never changed or deleted. Example for "Baked Penne":

| version_no | When | What happened | content_hash |
|---|---|---|---|
| 1 | 27 Nov, scrape 6 | first time we saw it | `a1f3…` |
| — | 30 Nov, scrape 9 | re-scraped, nothing changed, so **no new row** | (same `a1f3…`) |
| 2 | 2 Dec, scrape 12 | the test copy was edited: 60 → 45 min | `7c90…` |

*Embedded comparison:* firmware releases. Each release stays archived, and a new one is cut only when the content changes.

The single transaction at the end of a job (section 5) does most of the work: a killed worker either committed everything or nothing. The constraints below make a second run harmless even if the first one did commit. Each row answers: "worker 1 ran the job for Baked Penne in scrape 9, and then worker 2 ran the same job again. Why is there still no duplicate or wrong result?"

| Write | How a repeat becomes harmless |
|---|---|
| Raw fetch record | Unique on `(scrape_id, url)`. A second insert updates the same row instead of adding one |
| New document version | Unique on `(page_id, content_hash)`. A repeat with the same content is ignored. The version number is assigned inside the transaction while that page's row is locked, so two workers can't both create "version 3" |
| Links stored for a version | Unique on `(version_id, target_url, position)`. A repeated insert of the same link is ignored. `position` (the link's order on the page) is in the key because a page can legitimately link to the same target twice, for example in the text and in a "related recipes" box. Those are two real links, not a duplicate |
| Tables extracted from the page (`doc_tables`, for example a nutrition table) | Each one points to the version it came from, and they're written only when that version is new. If the repeat run creates no new version, it writes no tables |
| Child jobs | Unique on `(scrape_id, url)`, inserted with `ON CONFLICT DO NOTHING` |
| Finishing the job | Only matches while this worker still owns the job, so a worker whose lease expired can't overwrite the newer owner's result |
| scrape progress numbers | Counted from `jobs` rows by status, never kept as a `+1` counter that a repeat would inflate |

### What happens to each kind of failure

"Dead" doesn't mean a process was killed. It means a job has failed too many times and won't be retried automatically. The worker handling the last attempt decides it.

| What happened | Job ends as | Why |
|---|---|---|
| 429, 503, timeout, connection error, other 5xx | retried with backoff, then `dead` after N attempts | Temporary problems that may clear |
| An unexpected exception in our own code (for example a parser bug on an odd page) | retried, then `dead` | Counted as an attempt, so a bug can't loop forever |
| The worker disappeared (killed, out of memory) and the lease expired | reclaimed, attempt counted, then `dead` if it keeps happening | Covers poison pages |
| The job ran past the 2-minute maximum (hung worker) | lease stops being renewed, then reclaimed as above | Covers infinite loops |
| 404 or 410 | `removed`, page marked removed, old versions kept | The page is gone. The brief says mark it, don't delete it |
| Blocked by robots.txt | `skipped` | We chose not to fetch it |
| Fetched, but fails schema validation | `done`, with `rejection_reason` on the fetch | The fetch worked. The content was rejected and logged, not retried |

### A worker killed in the middle of a job

```mermaid
sequenceDiagram
    participant W1 as Worker 1
    participant DB as Postgres (jobs table + data)
    participant W2 as Worker 2
    W1->>DB: claim job X (status running, owner W1, lease 30 s)
    W1->>W1: fetching page X…
    Note over W1: docker kill — nothing committed, lease no longer renewed
    W2->>DB: look for a due job
    Note over DB: X's lease has expired, so X counts as due
    DB-->>W2: claim job X (owner W2, new lease, attempts + 1, last_error 'worker lost')
    W2->>W2: fetch, clean, validate page X
    W2->>DB: ONE TRANSACTION: raw fetch, version, links, child jobs, X = done
    Note over DB: one copy of everything — W1 never committed
```

The other failure scenarios, and how each is shown in the video using the test server:

| Scenario | What the test server does | What we expect to see |
|---|---|---|
| Worker killed mid-task (`docker kill`: an instant `SIGKILL`, no cleanup, like pulling the power) | Slow page (20 s), so the kill lands mid-job | Within about 30 s another worker reclaims and finishes it. One row, no duplicates |
| Network timeout | Waits longer than our timeout on the first 2 tries, then answers | Retries with growing gaps, then success |
| Throttling | Returns 429 with `Retry-After: 5` | The job's `run_after` is 5 s later. Then it succeeds |
| URL that always fails | Always returns 500 | After 5 attempts it's in the DLQ with its error. An admin retries it from the UI |

In the video, each scenario is shown on the dashboard (job status, DLQ) and in the worker logs (`docker compose logs -f worker`), which print every retry, wait time and lease reclaim.

Postgres itself crashing is not one of the brief's scenarios. If it happens, the containers reconnect when it's back, and any job left `running` is reclaimed when its lease expires.

---

## 7. Data model (first draft)

```mermaid
erDiagram
    scrapes ||--o{ jobs : "queue + seen set + DLQ"
    scrapes ||--o{ fetches : produces
    pages ||--o{ fetches : "fetched as"
    pages ||--o{ document_versions : "has versions"
    document_versions ||--o{ doc_tables : contains
    document_versions ||--o{ links : contains
```

| Table | One row is… | Main columns |
|---|---|---|
| `scrapes` | one scrape run; its `id` is the `scrape_id` stamped on every job, fetch and version it produces | site, mode (full / incremental), status (running / finished), max_pages, max_depth (copied from `sites.yaml` at start, so editing the file doesn't change a running scrape), started_at, finished_at |
| `jobs` | one URL in one scrape: the queue, the "seen" set and the DLQ in one table | scrape, site, host, url (unique per scrape), depth, status (queued / running / done / skipped / removed / dead), attempts, run_after, lease_until, worker_id, last_error, retried_at. Partial index `jobs_ready` on queued jobs |
| `domain_slots` | one domain's rate limit | host (unique), interval_sec, next_slot_at |
| `workers` | one worker container | worker_id (container hostname), started_at, last_heartbeat |
| `pages` | one normalized URL we know about | url (unique), site, status (active / removed), etag, last_modified, latest_version_id, last_checked_at |
| `fetches` | one raw fetch | scrape, page (unique together), status code, headers (JSONB), raw HTML, fetched_at, fetcher used, rejection_reason (set if schema validation failed) |
| `document_versions` | one cleaned version of a page | page, version number, title, blocks (JSONB), site_fields (JSONB, the common recipe schema of 4.10), content_hash, scrape, scraped_at, search_vector (tsvector, GIN-indexed). Unique `(page, content_hash)` and `(page, version number)` |
| `doc_tables` | one table extracted from the page (an HTML `<table>`, such as nutrition) | version, position, caption, header (JSONB), rows (JSONB) |
| `links` | one link on a page | source version, target URL (normalized), link text, position. Unique `(version, target URL, position)` |
| `users` | a login | username, password hash, role |

That's 10 tables, plus Alembic's own `alembic_version`. There's no `sites` table: sites are configured only in `sites.yaml`, which every worker reads at start-up, and `scrapes`, `jobs` and `pages` store the site's name. There's no separate DLQ table (a dead job is a `jobs` row with `status = 'dead'`, which already carries the URL, last error and attempt count) and no separate rejections table (`fetches.rejection_reason`).

How versioning works (see the definition of a version in section 6): the "document" the brief describes is a `pages` row together with its versions. "Current" is the version referenced by `latest_version_id`. A change adds a version row, and old rows are never updated or deleted. A disappeared page has `status = removed`, and all its versions stay.

**Changing the schema.** There are two kinds of schema:
- **The database schema** is one structure covering all tables. It changes only through **Alembic migrations**: small numbered scripts (for example `0007_add_author_to_pages.py` containing `ALTER TABLE … ADD COLUMN …`), each with an undo step. The `migrate` container applies any new ones at start-up, and existing data stays. *Embedded comparison:* an EEPROM layout version plus one upgrade routine per version.
- **The document schema** is the Pydantic model (4.9, 4.10). Most new recipe fields live inside JSONB, so adding one needs no migration, only a model and extractor change.
- **Policy:** during development (until about 1 Dec), when the document schema changes, wipe the data and re-scrape. After the final scrapes for the demo and the export, avoid schema changes. If one is unavoidable, re-scrape, so versions only ever reflect real site changes. Re-cleaning stored raw HTML with new code would change content hashes and produce false "new versions". Because of this policy, there is no `schema_version` column: every row would hold the same value. It can be added later by one migration (`DEFAULT 1`) if Phase 2 ever needs to mix schema versions.

**Phase 2 notes:** the blocks keep headings and order, which is what RAG needs to split text into sensible chunks. The `site_fields` ingredient lists and the `links` table are the raw material for a GraphRAG graph (recipe → ingredient → cuisine). Embeddings can be added later as a `pgvector` column on `document_versions`.

---

## 8. API endpoints

All of them require a token except `/health` and `/auth/login`. Admins can call everything a viewer can.

| Endpoint | Role | What it does |
|---|---|---|
| `POST /auth/login` | public | Username and password in, token out |
| `POST /scrapes` | admin | Start a scrape for a site: `{site, mode: full or incremental, max_pages (optional override)}`. Refused while that site already has a running scrape. The UI's "Start scrape" button sends exactly this request; the same request can come from `curl`, a script or the Swagger page |
| `GET /scrapes`, `GET /scrapes/{id}` | viewer | Progress (jobs by status: queued, running, done, skipped, removed, dead) and recent errors |
| `GET /pages/{id}/raw` | viewer | Raw HTML and fetch details of the latest fetch |
| `GET /documents` | viewer | Cleaned documents, filterable by site and status, paginated |
| `GET /documents/{id}` | viewer | One document's latest version |
| `GET /documents/{id}/versions` | viewer | Version history (and `/versions/{n}` for one version) |
| `GET /search?q=&site=` | viewer | Full-text search with highlighted snippets |
| `GET /dlq`, `POST /dlq/{id}/retry` | admin | Dead jobs, and retrying one |
| `GET /health` | public | Database reachable, queue length, active workers |

---

## 9. UI pages (Streamlit)

1. **Login**: username and password. The token is kept for the session.
2. **Dashboard** (refreshes every 3–5 s): per-scrape progress bars, queue length, active workers, recent errors. Admins also see "Start scrape" (site, full or incremental) and the DLQ list with "Retry" buttons.
3. **Search**: a keyword box and a site filter. Results show the title, site and a highlighted snippet, and link to the document page.
4. **Document page**: the cleaned blocks rendered in order (headings, lists, tables), the source URL, and a version history, so you can pick an older version to view.

---

## 10. Code layout and configuration

```
recipe-scraper/
├── docker-compose.yml        # all containers; workers scale with --scale worker=N
├── .env.example              # every setting, no real secrets
├── sites.yaml                # per site: start URLs, fetcher, rate, limits, selectors
├── scraper/                  # shared Python package used by worker, api, testserver
│   ├── config.py             # reads env vars and sites.yaml
│   ├── urls.py               # normalization, scrape-limit checks
│   ├── robots.py             # robots.txt fetch, 1-hour in-memory cache, check
│   ├── queue.py              # claim / renew lease / finish / retry / dead-letter
│   ├── ratelimit.py          # per-domain time-slot reservation
│   ├── fetchers/http.py      # httpx fetcher
│   ├── fetchers/browser.py   # Playwright fetcher
│   ├── clean.py              # HTML to blocks, tables, links
│   ├── extract.py            # JSON-LD and selector-based site fields
│   ├── schema.py             # Pydantic models
│   ├── db/                   # SQLAlchemy models, Alembic migrations
│   └── store.py              # the end-of-job transaction, versioning
├── worker/main.py            # the loop: claim, process (section 5), finish
├── api/main.py               # FastAPI app
├── ui/app.py                 # Streamlit app
├── testserver/main.py        # site B, fault injection, benchmark pages
├── autoscaler/main.py        # bonus
├── bench/run.py              # 1/2/4-worker benchmark and chart
├── tests/                    # pytest, with fixtures/*.html saved pages
├── docs/compliance/          # dated copies of each site's robots.txt and terms
└── .github/workflows/ci.yml  # ruff, pytest (with Postgres), docker build
```

Containers: `postgres`, `migrate`, `api`, `ui`, `worker` (×N), `testserver`, and `autoscaler` (bonus). `worker` is the only image containing Chromium (about 1.5 GB). The others use a slim Python image. Every setting (database URL, rate limits, lease length, passwords, token secret) comes from environment variables.

---

## 11. Benchmark plan

- **Target:** 500+ generated pages on the test server, each with a fixed 200 ms delay to imitate a real network, and a rate limit set high enough not to be the bottleneck.
- **Runs:** 1, 2 and 4 workers, the same scrape each time, starting from an empty database. Record total time and pages per minute. `bench/run.py` drives the runs and draws the chart.
- **Expected shape, to be checked against measurements:** close to 2× from 1 to 2 workers. Less than 4× at 4 workers, because the laptop's 4 cores (8 threads) are shared with Postgres, the test server and the parser. Postgres now does both the queue and the data writes, so every page costs a claim, a lease renewal or two, and the end-of-job transaction, all in one database. A second run with the rate limit at 5 requests per second shows the other ceiling: adding workers can't beat the per-domain limit.
- **What we also measure:** the claim query's time, using `EXPLAIN ANALYZE`, and its share of total time, to show whether the queue itself is part of the slowdown. The ramp-up at scrape start (only one worker busy until the first list page is processed) is a second or two, and is mentioned if the 1-worker and 4-worker times look closer than expected.

---

## 12. Open questions for the review

1. Is a home-made Postgres queue (about 150–200 lines) the right risk for the 25-point section, or should we start with Procrastinate?
2. Is a 30-second lease renewed every 10 seconds, with a 2-minute maximum job time, right? Shorter makes the kill demo faster, but a worker paused by a slow browser render could lose its lease and have its job taken over.
3. Is a single worker image that starts Chromium only when needed the right call, or should there be separate HTTP and browser worker services? The brief's `--scale worker=4` suggests one service.
4. Should raw HTML live in Postgres, or on disk with a path in the database? About 1,000 pages × ~100 KB is ~100 MB, so Postgres seems fine.
5. Pages are marked "removed" only on 404/410. Should a page that a full scrape no longer finds also count as removed?
6. Is Streamlit acceptable for "login with admin and viewer views", given that the api, not the ui, enforces roles?
