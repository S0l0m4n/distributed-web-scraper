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
