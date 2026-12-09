"""Start a scrape: one row in scrapes, plus one queued job per start URL, and the
rate limit for the site's host (domain_slots).

A full scrape starts from the site's start URLs and follows links. An incremental
scrape re-checks every page of the site we already know, and follows no links: the
content hash shows which changed, and a 404/410 marks a page removed. A seeded scrape
starts from a list of URLs we've never fetched (one per line in a file), and by default
follows no links (max depth 0).

Run from the repo root:
    python -m scraper.start wikibooks
    python -m scraper.start wikibooks --max-pages 20
    python -m scraper.start wikibooks --incremental
    python -m scraper.start wikibooks --seed-file seeds.txt
    python -m scraper.start wikibooks --seed-file seeds.txt --max-depth 1 --max-pages 2000

Workers then pick the jobs up. Later, POST /scrapes in the API calls start_scrape().
"""
import argparse
from urllib.parse import urlsplit

from scraper.config import DEFAULT_REQUEST_INTERVAL, load_sites
from scraper.db import connect, create_tables
from scraper.links import link_kind
from scraper.urls import normalize

# Create the host's slot row, or update its interval if sites.yaml changed.
# An existing row keeps its next_slot_at, so a scrape already running isn't disturbed.
SET_INTERVAL = """
INSERT INTO domain_slots (host, interval_s) VALUES (%s, %s)
ON CONFLICT (host) DO UPDATE SET interval_s = EXCLUDED.interval_s
"""


def usable_seeds(conn, cfg, seeds):
    """The seed URLs worth queueing, normalized, in their given order. Dropped: anything
    that isn't a web page URL, anything a link on the site's own pages wouldn't be queued
    for (another host, or not matching its follow/pagination patterns, or excluded),
    repeats, and URLs we already know (in pages). robots.txt is checked by the worker,
    as for every job."""
    urls = [u for u in map(normalize, seeds) if u and link_kind(u, cfg)]
    urls = list(dict.fromkeys(urls))  # repeats dropped, first one kept
    known = {row[0] for row in conn.execute(
        "SELECT url FROM pages WHERE url = ANY(%s)", (urls,))}
    return [u for u in urls if u not in known]


def start_scrape(conn, site, sites, max_pages=None, incremental=False, seeds=None,
                 max_depth=None):
    """Create a scrape of `site` and queue its first jobs. Returns the new scrape id.

    sites: the dict from load_sites(). max_pages: overrides the site's default.
    incremental: queue every known page of the site instead of its start URLs.
    seeds: queue these URLs instead (see usable_seeds), as a "seeded" scrape. max_pages
    then defaults to the number of seeds, and max_depth to 0: exactly the seeds.
    max_depth: overrides the site's default (or a seeded scrape's 0).
    Raises ValueError if an incremental scrape has no known pages to re-check, if no
    seed is usable, or if a seeded scrape may follow links but has no max_pages.
    """
    cfg = sites[site]
    interval = cfg.get("request_interval", DEFAULT_REQUEST_INTERVAL)
    if seeds is not None and incremental:
        raise ValueError("a scrape is seeded or incremental, not both")
    with conn.transaction():  # all of it appears together, or not at all
        if seeds is not None:
            kind = "seeded"
            max_depth = max_depth or 0
            if max_depth > 0 and not max_pages:
                # The seeds alone would fill the scrape: no room for the links followed.
                raise ValueError("--max-depth above 0 needs --max-pages: how many jobs "
                                 "in all, seeds included")
            urls = usable_seeds(conn, cfg, seeds)
            if not urls:
                raise ValueError("no seed URL left to fetch: all known, repeated or "
                                 "not of this site")
            urls = urls[:max_pages] if max_pages else urls
            max_pages = max_pages or len(urls)
        elif incremental:
            urls = [row[0] for row in conn.execute(
                "SELECT url FROM pages WHERE site = %s ORDER BY id", (site,))]
            if not urls:
                raise ValueError(f"no known pages of {site}: run a full scrape first")
            urls = urls[:max_pages] if max_pages else urls
            max_pages = len(urls)  # every known page, removed ones included
            kind = "incremental"
        else:
            urls = [normalize(url) for url in cfg["start_urls"]]
            max_pages = max_pages or cfg["max_pages"]
            kind = "full"
        if max_depth is None:
            max_depth = cfg["max_depth"]

        scrape_id = conn.execute(
            "INSERT INTO scrapes (site, max_pages, max_depth, kind) VALUES (%s, %s, %s, %s)"
            " RETURNING id",
            (site, max_pages, max_depth, kind),
        ).fetchone()[0]
        for host in {urlsplit(url).netloc for url in urls}:
            conn.execute(SET_INTERVAL, (host, interval))
        for url in urls:
            conn.execute(
                "INSERT INTO jobs (scrape_id, site, host, url, depth) VALUES (%s, %s, %s, %s, 0)"
                " ON CONFLICT (scrape_id, url) DO NOTHING",
                (scrape_id, site, urlsplit(url).netloc, url),
            )
    return scrape_id


def main():
    sites = load_sites()
    parser = argparse.ArgumentParser(description="Start a scrape of one site.")
    parser.add_argument("site", choices=sorted(sites))
    parser.add_argument("--max-pages", type=int, help="override the site's max_pages")
    parser.add_argument("--max-depth", type=int,
                        help="override the site's max_depth (a seeded scrape's default: 0)")
    parser.add_argument("--incremental", action="store_true",
                        help="re-check every known page of the site instead of scraping from "
                             "its start URLs")
    parser.add_argument("--seed-file", type=argparse.FileType(encoding="utf-8"),
                        help="start from these URLs (one per line) instead of the start URLs; "
                             "known ones are dropped")
    args = parser.parse_args()
    seeds = None
    if args.seed_file:
        seeds = [line.strip() for line in args.seed_file if line.strip()]

    with connect() as conn:
        create_tables(conn)
        try:
            scrape_id = start_scrape(conn, args.site, sites, args.max_pages, args.incremental,
                                     seeds, args.max_depth)
        except ValueError as e:
            parser.error(str(e))  # prints the message and exits with status 2
        kind, queued = conn.execute(
            "SELECT kind, (SELECT count(*) FROM jobs WHERE scrape_id = %(id)s)"
            " FROM scrapes WHERE id = %(id)s", {"id": scrape_id}).fetchone()
    print(f"Started {kind} scrape {scrape_id} of {args.site}: {queued} jobs queued")
    if seeds is not None and queued < len(seeds):
        print(f"{len(seeds) - queued} of {len(seeds)} seed URLs dropped: known, repeated, "
              "not of this site, or past --max-pages")


if __name__ == "__main__":
    main()
