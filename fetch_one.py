"""Step 1: download one web page and store it as one row in Postgres."""
import os
from datetime import datetime, timezone

import psycopg
import requests
from dotenv import load_dotenv

URL = "https://en.wikibooks.org/wiki/Cookbook:Pancakes"
# Wikimedia asks bots to identify themselves with a contact.
USER_AGENT = "OnRampScraperBot/0.1 (student assignment; contact: S0l0m4n on GitHub)"

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS pages (
    id          SERIAL PRIMARY KEY,
    url         TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    fetched_at  TIMESTAMPTZ NOT NULL,
    html        TEXT NOT NULL
);
"""


def main():
    load_dotenv()  # reads .env into os.environ

    resp = requests.get(URL, headers={"User-Agent": USER_AGENT}, timeout=10)
    fetched_at = datetime.now(timezone.utc)
    print(f"GET {URL} -> {resp.status_code}, {len(resp.text)} chars")

    conninfo = (
        f"host={os.environ['POSTGRES_HOST']} port={os.environ['POSTGRES_PORT']} "
        f"dbname={os.environ['POSTGRES_DB']} user={os.environ['POSTGRES_USER']} "
        f"password={os.environ['POSTGRES_PASSWORD']}"
    )
    # 'with' commits on success and closes the connection.
    with psycopg.connect(conninfo) as conn:
        conn.execute(CREATE_TABLE)
        row_id = conn.execute(
            "INSERT INTO pages (url, status_code, fetched_at, html) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (URL, resp.status_code, fetched_at, resp.text),
        ).fetchone()[0]

    print(f"Saved as pages.id = {row_id}")


if __name__ == "__main__":
    main()
