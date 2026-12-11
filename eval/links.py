"""Do the link edges help graph mode find its pages? The questions' retrieval with the graph
as it is, and without its REFERS_TO edges (made from Phase 1's link table, doc_links:
scraper/kg_resolve.py). No model calls: the questions' vectors must be cached, as they are
after eval/run.py.

The edges are hidden, not deleted: a temporary table named kg_edge, which only this connection
sees, takes the place of the real one, and goes when the connection closes.

Run from the repo root: python -m eval.links
"""
import json

from eval.report import CATEGORIES, all_hit
from eval.run import QUESTIONS
from scraper.answer import graph_sources
from scraper.db import connect

HIDE_LINKS = """
CREATE TEMPORARY TABLE kg_edge AS SELECT * FROM public.kg_edge WHERE type <> 'REFERS_TO';
CREATE INDEX ON pg_temp.kg_edge (src_id);
CREATE INDEX ON pg_temp.kg_edge (dst_id);
ANALYZE pg_temp.kg_edge;
"""


def found_all(conn, questions):
    """The ids of the questions whose source URLs are all in graph mode's top 5 pages."""
    return {q["id"] for q in questions
            if all_hit(q | {"retrieved_urls": graph_sources(conn, q["question"])[1]})}


def main():
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    with connect() as conn:
        with_links = found_all(conn, questions)
        conn.execute(HIDE_LINKS)
        without = found_all(conn, questions)
    print("Questions with every source page in graph mode's top 5 (All@5):\n\n"
          "| Category | n | Without link edges | With link edges |\n|---|---|---|---|")
    for category in [*CATEGORIES, "**all**"]:
        ids = {q["id"] for q in questions if category in (q["category"], "**all**")}
        print(f"| {category} | {len(ids)} | {len(ids & without)} | {len(ids & with_links)} |")
    print(f"\nFound only with them: {sorted(with_links - without)};"
          f" only without: {sorted(without - with_links)}")


if __name__ == "__main__":
    main()
