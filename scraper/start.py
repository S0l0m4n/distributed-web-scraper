"""Start a scrape: one row in scrapes, plus one queued job per start URL.

Run from the repo root:
    python -m scraper.start wikibooks
    python -m scraper.start wikibooks --max-pages 20

Workers then pick the jobs up. Later, POST /scrapes in the API calls start_scrape().
"""
import argparse
from urllib.parse import urlsplit

from scraper.config import load_sites
from scraper.db import connect, create_tables
from scraper.urls import normalize


def start_scrape(conn, site, sites, max_pages=None):
    """Create a scrape of `site` and queue its start URLs. Returns the new scrape id.

    sites: the dict from load_sites(). max_pages: overrides the site's default.
    """
    cfg = sites[site]
    with conn.transaction():  # the scrape and its start jobs appear together, or not at all
        scrape_id = conn.execute(
            "INSERT INTO scrapes (site, max_pages, max_depth) VALUES (%s, %s, %s) RETURNING id",
            (site, max_pages or cfg["max_pages"], cfg["max_depth"]),
        ).fetchone()[0]
        for url in cfg["start_urls"]:
            url = normalize(url)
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
