"""Print the chunks the chunker makes for one document, to check the chunking rules.

Run from the repo root: python -m utils.show_chunks <url> [small|large]
"""
import sys

from scraper.chunk import SETTINGS, chunk_document
from scraper.db import connect


def main():
    if len(sys.argv) < 2 or (len(sys.argv) > 2 and sys.argv[2] not in SETTINGS):
        sys.exit("usage: python -m utils.show_chunks <url> [small|large]")
    url = sys.argv[1]
    setting = sys.argv[2] if len(sys.argv) > 2 else "large"
    with connect() as conn:
        row = conn.execute("""SELECT v.title, v.blocks, v.recipe FROM current_versions v
            JOIN pages p ON p.id = v.page_id WHERE p.url = %s""", (url,)).fetchone()
    if row is None:
        sys.exit(f"no current document for {url}")
    for i, chunk in enumerate(chunk_document(*row, SETTINGS[setting])):
        print(f"===== chunk {i}: {chunk.token_count} tokens")
        print(chunk.text)


if __name__ == "__main__":
    main()
