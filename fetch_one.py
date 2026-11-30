"""Step 1: download one web page and store it as one row in Postgres."""
from datetime import datetime, timezone

import requests

from db import connect, create_tables

URL = "https://en.wikibooks.org/wiki/Cookbook:Pancake"
# Wikimedia asks bots to identify themselves with a contact.
USER_AGENT = "OnRampScraperBot/0.1 (student assignment; contact: S0l0m4n on GitHub)"


def main():
    resp = requests.get(URL, headers={"User-Agent": USER_AGENT}, timeout=10)
    fetched_at = datetime.now(timezone.utc)
    print(f"GET {URL} -> {resp.status_code}, {len(resp.text)} chars")

    with connect() as conn:
        create_tables(conn)
        row_id = conn.execute(
            "INSERT INTO pages (url, status_code, fetched_at, html) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (URL, resp.status_code, fetched_at, resp.text),
        ).fetchone()[0]

    print(f"Saved as pages.id = {row_id}")


if __name__ == "__main__":
    main()
