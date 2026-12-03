# Report notes

Points to work into the Phase 1 report: things not built, and why.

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
- **Two extra endpoints for the dashboard:** `GET /scrapes` (recent scrapes with progress) and
  `GET /workers` (each worker's heartbeat, active or not).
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
