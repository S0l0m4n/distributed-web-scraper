"""Check that every URL in eval/questions.json is in pages. Run from the repo root."""
import json

from scraper.db import connect

qs = json.load(open("eval/questions.json"))
urls = {u for q in qs for u in q["source_urls"] + q["related_urls"]}
with connect() as conn:
    found = {r[0] for r in conn.execute("SELECT url FROM pages WHERE url = ANY(%s)", (list(urls),))}
print(len(urls), "URLs,", len(found), "found; missing:", sorted(urls - found))
