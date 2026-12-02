"""Start a scrape: one row in scrapes, plus one queued job per start URL, and the
rate limit for the site's host (domain_slots).

A full scrape starts from the site's start URLs and follows links. An incremental
scrape re-checks every page of the site we already know, and follows no links: the
content hash shows which changed, and a 404/410 marks a page removed.

Run from the repo root:
    python -m scraper.start wikibooks
    python -m scraper.start wikibooks --max-pages 20
    python -m scraper.start wikibooks --incremental

Workers then pick the jobs up. Later, POST /scrapes in the API calls start_scrape().
"""
import argparse
from urllib.parse import urlsplit

from scraper.config import DEFAULT_REQUEST_INTERVAL, load_sites
from scraper.db import connect, create_tables
from scraper.urls import normalize

# Create the host's slot row, or update its interval if sites.yaml changed.
# An existing row keeps its next_slot_at, so a scrape already running isn't disturbed.
SET_INTERVAL = """
INSERT INTO domain_slots (host, interval_s) VALUES (%s, %s)
ON CONFLICT (host) DO UPDATE SET interval_s = EXCLUDED.interval_s
"""


def start_scrape(conn, site, sites, max_pages=None, incremental=False):
    """Create a scrape of `site` and queue its first jobs. Returns the new scrape id.

    sites: the dict from load_sites(). max_pages: overrides the site's default.
    incremental: queue every known page of the site instead of its start URLs.
    Raises ValueError if an incremental scrape has no known pages to re-check.
    """
    cfg = sites[site]
    interval = cfg.get("request_interval", DEFAULT_REQUEST_INTERVAL)
    with conn.transaction():  # all of it appears together, or not at all
        if incremental:
            urls = [row[0] for row in conn.execute(
                "SELECT url FROM pages WHERE site = %s ORDER BY id", (site,))]
            if not urls:
                raise ValueError(f"no known pages of {site}: run a full scrape first")
            urls = urls[:max_pages] if max_pages else urls
            max_pages = len(urls)  # every known page, removed ones included
        else:
            urls = [normalize(url) for url in cfg["start_urls"]]
            max_pages = max_pages or cfg["max_pages"]

        scrape_id = conn.execute(
            "INSERT INTO scrapes (site, max_pages, max_depth, kind) VALUES (%s, %s, %s, %s)"
            " RETURNING id",
            (site, max_pages, cfg["max_depth"], "incremental" if incremental else "full"),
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
    parser.add_argument("--incremental", action="store_true",
                        help="re-check every known page of the site instead of scraping from "
                             "its start URLs")
    args = parser.parse_args()

    with connect() as conn:
        create_tables(conn)
        try:
            scrape_id = start_scrape(conn, args.site, sites, args.max_pages, args.incremental)
        except ValueError as e:
            parser.error(str(e))  # prints the message and exits with status 2
    kind = "incremental" if args.incremental else "full"
    print(f"Started {kind} scrape {scrape_id} of {args.site}")


if __name__ == "__main__":
    main()
