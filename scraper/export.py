"""Export the cleaned documents, every version, as one JSON Lines file per site:

    python -m scraper.export            (writes export/<site>.jsonl and export/README.md)

One line per page: its URL, site, removal time (if gone) and every version, oldest first,
each with its scrape time, content hash, title, type, recipe fields and content blocks.
export/ is git-ignored: Life & Lemons content is for private use and stays out of the repo.
"""
import argparse
import json
from pathlib import Path

from scraper.db import connect

# Where each site's content comes from and on what terms (docs/compliance/terms.md).
CREDITS = {
    "wikibooks": "Wikibooks contributors, https://en.wikibooks.org, licensed CC BY-SA 4.0 "
                 "(https://creativecommons.org/licenses/by-sa/4.0/). Cleaned and restructured.",
    "life-and-lemons": "Life & Lemons, https://life-and-lemons.com. Private use only, for "
                       "course assessment: do not republish.",
    "mealdb": "TheMealDB, https://www.themealdb.com (via its free API), served by our own test "
              "server as Site B.",
    "testfaults": "Our own test server's pages (fault demos and the editable test stew).",
}

VERSIONS = """
SELECT p.url, p.removed_at, v.version, f.fetched_at, v.content_hash, v.title, v.doc_type,
       v.recipe, v.blocks
FROM pages p
JOIN document_versions v ON v.page_id = p.id
JOIN fetches f ON f.id = v.fetch_id
WHERE p.site = %s
ORDER BY p.id, v.version
"""


def site_pages(conn, site):
    """Every page of `site` that has a document, as a dict with all its versions."""
    pages = {}
    rows = conn.execute(VERSIONS, (site,))
    for url, removed_at, version, fetched_at, hash_, title, doc_type, recipe, blocks in rows:
        page = pages.setdefault(url, {
            "url": url, "site": site,
            "removed_at": removed_at.isoformat() if removed_at else None, "versions": []})
        page["versions"].append({"version": version, "scraped_at": fetched_at.isoformat(),
                                 "content_hash": hash_, "title": title, "doc_type": doc_type,
                                 "recipe": recipe, "blocks": blocks})  # recipe None: reference
    return list(pages.values())


def export(conn, out_dir, sites=None):
    """Write <site>.jsonl for each site (default: every site with documents) and a README.
    Returns {site: number of pages}."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if sites is None:
        sites = [s for (s,) in conn.execute(
            "SELECT DISTINCT p.site FROM pages p JOIN document_versions v ON v.page_id = p.id "
            "ORDER BY 1")]
    counts = {}
    for site in sites:
        pages = site_pages(conn, site)
        with open(out_dir / f"{site}.jsonl", "w", encoding="utf-8") as f:
            for page in pages:
                f.write(json.dumps(page, ensure_ascii=False) + "\n")
        counts[site] = len(pages)
    write_readme(conn, out_dir, counts)
    return counts


def write_readme(conn, out_dir, counts):
    lines = ["# Recipe scraper: data export", "",
             "One JSON Lines file per site: one page per line, with every version of its "
             "cleaned document, oldest first.", "",
             "| Site | Documents | With several versions | Source and terms |", "|---|---|---|---|"]
    for site, n in counts.items():
        multi = conn.execute(
            "SELECT count(*) FROM pages p WHERE p.site = %s AND "
            "(SELECT count(*) FROM document_versions v WHERE v.page_id = p.id) > 1",
            (site,)).fetchone()[0]
        lines.append(f"| {site} | {n} | {multi} | {CREDITS.get(site, '')} |")
    (out_dir / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Export cleaned documents as JSON Lines.")
    parser.add_argument("out_dir", nargs="?", default="export")
    parser.add_argument("--sites", nargs="+", help="only these sites (default: all with documents)")
    args = parser.parse_args()
    with connect() as conn:
        counts = export(conn, args.out_dir, args.sites)
    for site, n in counts.items():
        print(f"{site}: {n} documents")
    print(f"written to {args.out_dir}/")


if __name__ == "__main__":
    main()
