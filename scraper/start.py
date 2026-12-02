"""Start a scrape: one row in scrapes, plus one queued job per start URL, and the
rate limit for the site's host (domain_slots).

Run from the repo root:
    python -m scraper.start wikibooks
    python -m scraper.start wikibooks --max-pages 20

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


def start_scrape(conn, site, sites, max_pages=None):
    """Create a scrape of `site` and queue its start URLs. Returns the new scrape id.

    sites: the dict from load_sites(). max_pages: overrides the site's default.
    """
    cfg = sites[site]
    interval = cfg.get("request_interval", DEFAULT_REQUEST_INTERVAL)
    with conn.transaction():  # all of it appears together, or not at all
        scrape_id = conn.execute(
            "INSERT INTO scrapes (site, max_pages, max_depth) VALUES (%s, %s, %s) RETURNING id",
            (site, max_pages or cfg["max_pages"], cfg["max_depth"]),
        ).fetchone()[0]
        for url in cfg["start_urls"]:
            url = normalize(url)
            conn.execute(SET_INTERVAL, (urlsplit(url).netloc, interval))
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
    args = parser.parse_args()

    with connect() as conn:
        create_tables(conn)
        scrape_id = start_scrape(conn, args.site, sites, args.max_pages)
    print(f"Started scrape {scrape_id} of {args.site}")


if __name__ == "__main__":
    main()
