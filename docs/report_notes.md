# Report notes

Points to work into the Phase 1 report: things not built, and why.
Phase 2 notes are in `report_notes_phase2.md`.

## Not built: conditional requests (ETag / Last-Modified)

**The brief (Task 2.3):** "Use ETag / Last-Modified headers where the site supports them, and
the content hash otherwise."

**What the sites support** (checked 3 Dec 2026):
- **Wikibooks** sends `Last-Modified` but no `ETag`. A request with `If-Modified-Since` set to
  that date returned **304 Not Modified with 0 bytes**, instead of about 70 KB of HTML:
  ```
  curl -sI https://en.wikibooks.org/wiki/Cookbook:Guacamole_I
    -> 200, last-modified: Wed, 18 Nov 2026 22:14:23 GMT
  curl -H "If-Modified-Since: Wed, 18 Nov 2026 22:14:23 GMT" .../Cookbook:Guacamole_I
    -> 304, 0 bytes
  ```
- **Life & Lemons** sends neither header, so only the content hash can detect changes there.

**What we do instead:** every fetch downloads the full page, and the content hash of the cleaned
document decides whether a new version is stored. Change detection is therefore complete for
every site. What's missing is only the bandwidth saving on Wikibooks.

**Why not built:** time. It needs two more columns on `fetches` (the `Last-Modified` and
`ETag` values), the request header on re-checks of known pages, a 304 branch in the worker that
records the page as unchanged without a body, and tests. That's about the size of the
removed-pages and incremental-scrape work, at the point when the API, UI, test server and
benchmark were still to be built.

**How it would work:** an incremental scrape sends `If-Modified-Since` (or `If-None-Match`
for sites with an `ETag`) for each known page. A 304 means unchanged: no download, no
cleaning, no new version. A 200 goes through the content hash as now, because a new
`Last-Modified` date doesn't prove the cleaned content changed.

## Decision: where a Life & Lemons scrape starts

The site has XML sitemaps (Yoast SEO, 374 posts), but our workers read links from HTML pages
only. The scrape therefore starts at the HTML recipe category,
`https://life-and-lemons.com/category/recipes/` (6 posts per page, about 44 pages), and follows
its `page/N/` pagination links. Posts sit at the site root (`/watermelon-feta-salad/`), so the
document pattern is "one path segment". Site pages in the menu and footer (about, contact,
legal disclaimer, …) are excluded by name. Recipe fields come from the JSON-LD each recipe page
embeds for search engines; no site-specific extraction code was needed.

**Alternative not taken:** reading the sitemap would list every post directly, without the 44
list pages, but needs a second link extractor for XML.

## Not built: duplicate-content check

Life & Lemons republishes some recipes under a numbered URL (`…-ricotta-7/`,
`…-beetroot-pasta-3/`). Each URL becomes its own document, so near-identical recipes appear more
than once in search. A check could compare content hashes (or ingredient lists) across pages of a
site and mark later copies as duplicates. Not built for lack of time; it doesn't affect
correctness of scraping, versioning or change detection.

## Decision: safe table creation when containers start together

Every container (workers, `scraper.start`, later the API) creates any missing tables at
start-up with `CREATE TABLE IF NOT EXISTS`. That statement checks, then creates, with no lock in
between: on an empty database, containers starting together can all see "no table", and all but
one fail with `duplicate key value violates unique constraint "pg_class_relname_nsp_index"`.

**Evidence:** 8 threads, each with its own connection, calling the table creation at the same
instant on an empty database, 5 rounds: **35 of 40 calls failed**. Until then the failure was
hidden by `restart: on-failure` (the crashed worker restarted and found the tables).

**Fix:** the schema runs in a transaction that first takes a Postgres advisory lock
(`pg_advisory_xact_lock`), a lock on a fixed number that every container asks for, like a
mutex. One container creates the tables; the others wait, then find them. Same test after the
fix: **0 of 40 failed**. The lock is released when the transaction ends, even if the container
dies.

**Alternative not taken:** a one-shot setup container that creates the tables, with every other
container waiting for it to finish (`depends_on: condition: service_completed_successfully`).
Clean, but a new service and more compose wiring; the lock is a few lines and also covers
`scraper.start` run from the laptop and the tests.

## API: deviations from the brief's suggested paths

- **`/scrapes` instead of `/crawls`:** the code says "scrape" throughout; the brief calls its
  paths suggestions.
- **Three extra endpoints for the UI:** `GET /scrapes` (recent scrapes with progress),
  `GET /workers` (each worker's heartbeat, active or not) and `GET /sites` (site names for the
  dropdowns).
- **Rejected documents** (fetched, but failing validation) are listed in `GET /scrapes/{id}` next
  to the jobs' errors: they end as `done` jobs with a stored reason, not as failures.
- **A document's id is its page id:** a document is a page with its versions, so
  `/documents/7`, `/documents/7/versions` and `/pages/7/raw` all refer to page 7.

## Search: what Postgres does with tag-like text

Postgres' text-search parser treats anything shaped like an HTML tag as a tag: in
`<script>alert(1)</script>` the tags *and the word between them* are skipped, both when indexing
and in `ts_headline` snippets. Our cleaned text rarely contains such text (the cleaner already
removed real tags), but the API still HTML-escapes every snippet before adding its own `<mark>`
tags, so text like "1 cup & 2 spoons < 3" can never be read as HTML by the UI.

## UI: one recipe layout, and the original page

**One layout for every site:** the document page shows each recipe as the same card, in the same
order: facts (serves, prep, cook, total; a dash when the page didn't give one), labels (category,
cuisine, tags; left out when empty), ingredients, method. This needed a `steps` field in the
recipe, extracted from JSON-LD `recipeInstructions` or from the method section of the page
("Procedure", "Method", ...), so the method sits in the same place whichever site it came from.
The rest of the cleaned page follows, block by block.

**The original page as fetched:** the worker stores only the page's HTML, not its stylesheets and
images (fetching those would mean 10-30 more requests per page against the sites' rate limits).
So the UI can show the fetched HTML in two ways, with a switch: unstyled, loading nothing from the
site; or (the default) dressed in the live site's current styles and images, the HTML still ours.
Scraped pages are untrusted, so before display the UI removes scripts, frames, event handlers and
`javascript:` links, and adds a Content-Security-Policy that blocks every script except one:
Streamlit's own script that measures the page's height (allowed by its SHA-256 hash), so the frame
is as tall as the page and the UI scrolls as one. An earlier version loaded the page as a `data:`
URL, which isolates it from the UI completely, but then the frame can't be measured and the page
scrolls inside a small window.

**Staying logged in after a refresh:** Streamlit keeps a tab's state on the server, and a
refresh starts a new session with none, so the login token is also kept in a browser cookie
(`SameSite=Strict`, expiring with the token, deleted on Log out). Streamlit can read cookies but not
set them, so a one-line script sets it, which means it can't be `HttpOnly`: any script running in
the UI's page could read it. The original-page frame shares the UI's origin, so this relies on the
two layers above (active content stripped, the policy allowing only Streamlit's script). Accepted
for a two-user internal tool; the token only reads data or starts scrapes, and expires.

**Alternative not taken:** storing every page's stylesheets and images at scrape time ("save page
complete"), for a faithful offline copy. Many more requests and much more storage, for a view used
only to compare the original with the cleaned version.

## Search ranking

Postgres full-text search with weights: a match in the **title** counts most (A), then in the
**ingredients or method** (B), then anywhere else on the page (C). So a recipe with "lemon" in
its ingredients ranks above a page that only says "pairs perfectly with lemon pasta". The rank is
divided by the log of the page's length, so long blog posts don't win by repeating a word. The
weighted index is computed by Postgres from the stored recipe fields (`jsonb_to_tsvector`).

## Test server: faults on cue, a page to edit, benchmark pages

All failure demos, the versioning demo and the scaling benchmark use our own test server
(`testserver/main.py`), never a real site: a real site can't be made to fail on cue, rarely
changes within a week, and its rate limit would hide the scaling.

**Faults:** a slow page (8 s, under the worker's 10 s timeout, to kill a worker mid-job), a page
that times out twice then answers, 429 with `Retry-After: 5` once, 503 once, and a page that
always answers 500. No worker code was written for them: they exercise the backoff, host pause,
leases and dead-letter queue built earlier.

**Benchmark pages:** 600 numbered copies of two real Wikibooks pages (Guacamole I and Banana
Bread I, about 65 KB each, CC BY-SA), cleaned with the Wikibooks settings, so each page costs
the worker what a real page costs. Each copy's title carries its number, so each is a distinct
document with its own content hash. Every reply waits 0.3 s, standing in for network time; the
site's rate limit is 50 requests/s, so the limit isn't what's measured.

**Alternatives not taken:** tiny generated pages (cleaning would be nearly free, flattering the
numbers); 600 real Wikibooks pages copied into the repo or downloaded per clone (600+ requests
to a real site for a measurement, and pages that change between clones). The trade-off: every
page costs about the same, so the runs are smoother than a real site's would be.

**Not built:** dropped connections. The worker treats a connection error like a timeout, which
the timeout page already shows.

## Site B: pages drawn by JavaScript, fetched with a browser

**What:** Site B is a recipe site whose pages arrive empty: the server sends a `<div>` and a
script, and the script fetches the recipe as JSON and builds the page. A plain HTTP request gets
no recipe and no links. It's served by our test server (`/spa/`) from 120 TheMealDB recipes
copied through their API (terms: `docs/compliance/terms.md`).

**How:** a per-site setting, `render: browser`. For those sites the worker loads the page in
headless Chromium (Playwright, `scraper/browser.py`), waits until the page stops making requests
("network idle"), and passes the finished HTML to the same cleaning, validation and storage as
any page. Other sites keep plain `requests`: a browser costs about 0.5–1 s and 100+ MB of memory
per worker, which only JavaScript sites need. One browser per worker process is started on the
first such job and reused; each page gets its own tab. Requests to other hosts (photos,
trackers) are blocked, so a scrape only ever talks to the host it chose.

**Rate limit:** each browser page makes two requests, the page and its JSON. Only the first books
a `domain_slots` slot, so the real rate is about twice the site's `request_interval` (0.5 s,
so about 4 requests/s to our own server). For a real JavaScript site we'd double the interval.

**Own host name:** Site B is reached as `http://spa:8080` (a Compose alias of the test
server), so it has its own rate limit and never shares one with the fault or benchmark sites.

**Lease:** unchanged at 30 s. A browser fetch takes about 0.7 s, plus about 1 s to start
Chromium on a worker's first browser job, well within the lease and the 10 s page timeout.

**Honest limits:** Site B is our own server, not a public site: chosen so the export can contain
it, and so the scrape is repeatable. The page waits for "network idle", which suits most
JavaScript sites but not ones that poll forever; those would need a per-site "wait for this
element" setting.

**Image size:** the browser grows the image from 177 MB to 994 MB:

| Layer | Size |
|---|---|
| Python slim base | ~120 MB |
| pip packages | 231 MB, of which ~170 MB is Playwright (it bundles its own Node.js driver) |
| Chromium headless shell + its system libraries (fonts, graphics, NSS) | 643 MB |
| Our code | < 1 MB |

It's less costly than it looks. The worker, API and test server images share these layers,
so the disk holds one copy. A worker on a plain-request site never starts Chromium, so its
memory doesn't change; a browser worker adds about 100–150 MB while Chromium runs. Microsoft's
official Playwright image is about 2 GB, so the headless-shell-only install is already the lean
choice. The real cost is the first download and a slower CI image build.

**Alternatives not taken:** a separate image without Playwright for the API and test server
(~200 MB; saves no disk, since layers are shared, and only helps if the API were deployed on
its own); hand-picked system libraries instead of `--with-deps` (perhaps 200 MB less, but a
missing font library can quietly break rendering).

## Bug found by the benchmark: a deadlock between workers

The first 4-worker benchmark run sent 166 of 612 jobs to the dead-letter queue with Postgres
"deadlock detected" errors. Cause: in the transaction that finishes a job, the worker first
saves the fetch (a row pointing at the `scrapes` row, so Postgres holds a light "key share"
lock on that row until commit), then `queue_links` locked the same row `FOR UPDATE` to keep its
`max_pages` count from going stale. `FOR UPDATE` waits for every other key share lock: two
workers each holding one and each wanting `FOR UPDATE` waited for each other.

**Fix:** `FOR NO KEY UPDATE`. It still makes a second worker queueing links for the same scrape
wait (the reason for the lock), but doesn't conflict with the key share locks foreign keys take.
A test reproduces the situation with two connections and a 1 s lock timeout: it failed before
the fix and passes after.

**Why it hadn't shown before:** real sites are rate-limited to one page every 1–2 s, so two
workers rarely finished pages of the same scrape at the same moment; when they did, the retry
logic absorbed it (the deadlock was counted as a failed attempt and retried). The benchmark's
fast pages made it constant. The worker's design (any error is a retry, five attempts, then
the dead-letter queue) kept every job accounted for: nothing was lost, the dead jobs could
have been retried from the UI. The benchmark was re-run from scratch after the fix.

## Export, and where the multiple versions come from

`python -m scraper.export` writes one JSON Lines file per site (one page per line, every
version of its document, oldest first) and a README with counts and credits. Final counts:
Wikibooks 197, Life & Lemons 254, Site B 120 documents. The export stays out of the public repo
(Life & Lemons is private use only) and goes to the instructor as a zip.

**Versions, honestly:** the brief asks for a document with several versions. The test stew has
two from a real edit of the page (beef, 60 min → lamb, 45 min; the versioning demo). Some
Wikibooks (8) and Life & Lemons (15) documents also have 2–3 versions, but those came from our
own cleaning code changing during development (e.g. the title fixes below) between scrapes,
not from the sites changing their pages. The pipeline is the same either way: a new content
hash makes a new version, and the old ones are kept.

## Cleaning fixes found by looking at the data

- **Stray escapes in titles:** some Life & Lemons JSON-LD writes `"` without the
  backslash, so a title read `Creamy Vegan u0022Chickenu0022 Fricassee`. The extractor now
  turns `u0022`, `u0026`, `u0027`, `u003c` and `u003e` back into their characters, only those
  the site is known to escape.
- **Wikibooks title prefix:** every Wikibooks title began with `Cookbook:`. A per-site
  `title_prefix` setting in `sites.yaml` removes it.

Both were found by reading search results in the UI, not by the tests: real data finds what
hand-written test pages don't.

## UI: navigation

No side panel. The dashboard is the start page with a search button (magnifying glass) in the
top-right corner; Search and each document have a back arrow in the same place (to the
dashboard, and back to the same search). An empty search lists every document (by title and
site), so there's always something to click. Log out is only on the dashboard. A document's
tabs load only when opened, so the slow parts (the original page with its live images) cost
nothing until asked for. Running scrapes are marked with a blue dot on the dashboard.

## Scaling benchmark: results

612 pages (12 list pages, 600 recipe pages of ~65 KB, cleaned with the Wikibooks settings),
0.3 s server delay per reply, rate limit 50 requests/s (never reached). Each run starts from an
empty database (`recipes_bench`) with N fresh worker containers; time is from the scrape's start
to its last finished job, read from the database. Two runs per worker count, interleaved
(1, 2, 4, 1, 2, 4) so a slow drift in the laptop's load hits every count equally. All 6 runs:
612 jobs done, 600 documents, 0 retries. Laptop: 8 cores, shared with Postgres, the test
server, the UI and API containers. Chart: `bench/chart.html` (data: `bench/results.csv`).

| Workers | Runs | Mean | Pages/min | Speedup | Efficiency |
|---|---|---|---|---|---|
| 1 | 289.0 s, 282.5 s | 285.8 s | 129 | ×1.00 | 100 % |
| 2 | 151.2 s, 156.1 s | 153.6 s | 239 | ×1.86 | 93 % |
| 4 | 80.2 s, 87.9 s | 84.1 s | 438 | ×3.41 | 85 % |

**Reading it:** one worker spends 0.47 s per page (285.8 s / 612). 0.3 s of it is `BENCH_DELAY`, a
plausible response time we chose, not a measurement of a real site: a longer delay would make the
speedup look better. The other 0.17 s is a subtraction, not timed directly: mainly parsing and
cleaning a 65 KB page and five database operations (claim, save the fetch, save the version,
queue links, finish), each of one or more SQL statements. Waiting scales perfectly (each worker waits
for its own replies); our own work doesn't quite, because the workers share one database and
one laptop. Perfect scaling at 4 workers would be 71 s; we lose about 13 s.

**Where the speedup stops growing, and why** (causes we expect, not measured one by one):
- **One host slot, booked by every claim.** All 612 pages are on one host, so every claim
  locks and updates the same `domain_slots` row. A worker that arrives while another is booking
  skips it (`SKIP LOCKED`), finds nothing claimable, and sleeps at least 50 ms before asking
  again. More workers means more of these collisions. This is the price of a rate limit that
  holds across all workers.
- **One database for everyone.** Every page costs several round trips and row locks
  (the scrape's row while queueing links, the page's row while saving a version). Postgres
  serves them all; with more workers, more of them wait on each other.
- **Shared CPU.** Four workers parsing pages at once compete with Postgres and the test server
  for the laptop's 8 cores.
- **Start and end:** list pages chain (each links the next), so the first seconds have little
  work to share out, and at the end some workers idle while the last pages finish.

At 4 workers we're still at 85 %: the curve bends but hasn't flattened. On a real site the
ceiling comes much sooner and from elsewhere: the per-host rate limit. Wikibooks at 1 request/s
gives 60 pages/min whatever the number of workers, because every worker books the same host's
slot. More workers only help when pages are spread over many hosts, or the site allows a high
rate.

**What we'd measure next:** time spent in `claim()` and in idle sleeps per worker (to confirm
the host-slot collisions), and runs at 8 workers to see where the curve flattens.

**Variation:** the two runs differ by 2–10 % (80 s vs 88 s at 4 workers), so differences of a
few percent between worker counts would mean nothing; the trend is clear above that.
