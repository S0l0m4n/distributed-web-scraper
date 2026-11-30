"""Put some URLs into the jobs table as 'queued'.

Run from the repo root: python -m scraper.seed

Safe to run again: a URL already in jobs is left alone (ON CONFLICT DO NOTHING).
"""
from scraper.db import connect, create_tables

BASE = "https://en.wikibooks.org/wiki/"
PAGES = [
    "Cookbook:Pancake",
    "Cookbook:Baked_Penne",
    "Cookbook:Coronation_Chicken",
    "Cookbook:1-2-3-4_Cake",
    "Cookbook:1-2_Chocolate_Cake",
    "Cookbook:Whole_Wheat_Pancakes",
    "Cookbook:Henry_Thiele%27s_Pancake",
    "Cookbook:Corny_Souffl%C3%A9",
    "Cookbook:Guacamole",
    "Cookbook:Pizza",
]


def main():
    with connect() as conn:
        create_tables(conn)
        added = 0
        for page in PAGES:
            cur = conn.execute(
                "INSERT INTO jobs (url) VALUES (%s) ON CONFLICT (url) DO NOTHING",
                (BASE + page,),
            )
            added += cur.rowcount  # 1 if inserted, 0 if already there
    print(f"Queued {added} new jobs ({len(PAGES) - added} were already there)")


if __name__ == "__main__":
    main()
