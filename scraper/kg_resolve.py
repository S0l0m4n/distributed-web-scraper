"""Entity resolution: join the graph's nodes that name the same thing, and link mentions
to the pages they point at.

Three rules (graph/ontology.md):
1. Exact: the same type and normalised name are one node. Applied as nodes are stored
   (scraper/kg_extract.py, node_key); every name used is kept in kg_alias.
2. Link: a page's node REFERS_TO the node of each page it links to, following redirects
   (Ager Soup -> Iru, the link's words "nune (locust bean cake)" kept as evidence). It is an
   edge, not a merge: Wikibooks links a word to the nearest general page ("Powdered sugar"
   -> Sugar, "evaporated milk" -> Condensed Milk), so a link says "see", not "is".
3. Loose: within a type (not recipes), names that differ only in punctuation, spacing or
   plurals, or as an inverted list ("chili, aji amarillo" and "aji amarillo chili"), are
   one node; a cuisine's "cuisine" and "cooking" are dropped ("Nigerian Cuisine" is
   "Nigerian"). These nodes are merged.

Run from the repo root:
  python -m scraper.kg_extract --rebuild           the graph from the cache, then rules 2 and 3
  python -m scraper.kg_extract --rebuild --check   also write graph/merge_check.csv to mark
  python -m scraper.kg_resolve                     rules 2 and 3 only (after workers add pages)
The check needs the rebuild: on a graph already resolved there is nothing left to merge.
"""
import argparse
import csv
import random
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from psycopg.types.json import Jsonb

from scraper.db import connect, create_tables
from scraper.kg_extract import singular

MERGE_CHECK = Path(__file__).resolve().parent.parent / "graph" / "merge_check.csv"
CUISINE_WORDS = {"cuisine", "cooking", "food"}


def words(text):
    """A name as a list of plain words: lower case, accents and punctuation gone, each word
    singular. Parenthesised words are kept: "nune (locust bean cake)" has four."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return [singular(w) for w in re.split(r"[^\w]+", text) if w]


def loose_key(node_type, name):
    """Rule 3's identity: the name's words, so punctuation, spacing and plurals don't count
    ("Stir-fry", "stir fry"; "goats cheese", "goat cheese"); an inverted list name turned
    round ("chili, aji amarillo" is "aji amarillo chili"); a cuisine without "cuisine". Other
    word orders stay apart: "milk chocolate" isn't "chocolate milk"."""
    name = re.sub(r"\([^)]*\)", " ", name).replace("'", "").replace("\u2019", "")
    if name.count(",") == 1:
        first, rest = name.split(",")
        name = f"{rest} {first}"
    ws = words(name)
    if node_type == "Cuisine":
        ws = [w for w in ws if w not in CUISINE_WORDS] or ws
    return " ".join(ws)


# --- rule 3: merges ---

MOVE_ALIASES = """
INSERT INTO kg_alias (node_id, alias) SELECT %(keep)s, alias FROM kg_alias WHERE node_id = %(drop)s
ON CONFLICT DO NOTHING
"""
MOVE_NODE_EVIDENCE = """
INSERT INTO kg_evidence (node_id, document_id, document_version, chunk_id, source_url, span)
SELECT %(keep)s, document_id, document_version, chunk_id, source_url, span
FROM kg_evidence WHERE node_id = %(drop)s
ON CONFLICT DO NOTHING
"""
MERGE_PROPS = """
UPDATE kg_node k SET props = d.props || k.props FROM kg_node d
WHERE k.id = %(keep)s AND d.id = %(drop)s
"""
EDGES_OF = "SELECT id, type, src_id, dst_id, props FROM kg_edge WHERE src_id = %s OR dst_id = %s"
SAVE_EDGE = """
INSERT INTO kg_edge (type, src_id, dst_id, props) VALUES (%s, %s, %s, %s)
ON CONFLICT (type, src_id, dst_id, props) DO UPDATE SET type = EXCLUDED.type
RETURNING id
"""
MOVE_EDGE_EVIDENCE = """
INSERT INTO kg_evidence (edge_id, document_id, document_version, chunk_id, source_url, span)
SELECT %s, document_id, document_version, chunk_id, source_url, span
FROM kg_evidence WHERE edge_id = %s
ON CONFLICT DO NOTHING
"""


def merge(conn, keep, drop):
    """Fold node drop into node keep: its aliases, evidence, properties and edges. Two edges
    that become the same are one edge with both pieces of evidence; an edge between the two
    nodes is dropped. Then drop is deleted (its old rows go with it)."""
    ids = {"keep": keep, "drop": drop}
    conn.execute(MOVE_ALIASES, ids)
    conn.execute(MOVE_NODE_EVIDENCE, ids)
    conn.execute(MERGE_PROPS, ids)
    for edge_id, type, src, dst, props in conn.execute(EDGES_OF, (drop, drop)).fetchall():
        src, dst = (keep if src == drop else src), (keep if dst == drop else dst)
        if src == dst:
            continue
        new_id = conn.execute(SAVE_EDGE, (type, src, dst, Jsonb(props))).fetchone()[0]
        conn.execute(MOVE_EDGE_EVIDENCE, (new_id, edge_id))
    conn.execute("DELETE FROM kg_node WHERE id = %s", (drop,))


def merge_loose(conn):
    """Rule 3. The node kept is one with a page (a URL) if any, else the oldest. Returns
    the merges as (type, kept name, merged name)."""
    groups = defaultdict(list)
    for id, type, key, name, has_url in conn.execute(
            "SELECT id, type, key, name, props ? 'url' FROM kg_node"
            " WHERE type <> 'Recipe' ORDER BY id").fetchall():
        groups[(type, loose_key(type, name))].append((not has_url, id, name))
    merges = []
    for (type, _), nodes in groups.items():
        if len(nodes) < 2:
            continue
        nodes.sort()  # one with a URL first, then the oldest
        (_, keep, keep_name), *rest = nodes
        for _, drop, drop_name in rest:
            merge(conn, keep, drop)
            merges.append((type, keep_name, drop_name))
    return merges


# --- rule 2: links ---

# Every link on a current page version, with its target after redirects (a redirect's
# fetch job was finished as 'skipped' with "alias of <real URL>": scraper/worker.py), and
# the version's first large chunk, the evidence's anchor.
LINKS = """
WITH redirect AS (
    SELECT DISTINCT ON (url) url, substr(last_error, length('alias of ') + 1) AS real
    FROM jobs WHERE status = 'skipped' AND last_error LIKE 'alias of %'
    ORDER BY url, id DESC),
first_chunk AS (
    SELECT DISTINCT ON (c.version_id) c.version_id, c.id, c.page_id, c.document_version,
           c.source_url
    FROM chunks c JOIN current_versions v ON v.id = c.version_id
    WHERE c.setting = 'large' ORDER BY c.version_id, c.position)
SELECT f.source_url, f.id AS chunk_id, f.page_id, f.document_version, l.text,
       coalesce(r.real, l.url) AS target
FROM doc_links l JOIN first_chunk f ON f.version_id = l.version_id
LEFT JOIN redirect r ON r.url = l.url
ORDER BY l.version_id, l.position
"""
SAVE_LINK_EVIDENCE = """
INSERT INTO kg_evidence (edge_id, document_id, document_version, chunk_id, source_url, span)
VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
"""


def link_pages(conn):
    """Rule 2. A page's node REFERS_TO the node of every page it links to (after
    redirects), with the link's words as the evidence's span: Ager Soup -> Iru, "nune
    (locust bean cake)". Page to page, because a node such as "chili" is shared by every
    recipe while a link is one page's: linking the mention would say every chili is aji
    amarillo. A page with two nodes (its chunks were typed differently) links from and to
    both. Returns the links made as (page, linked page, link text, page URL)."""
    pages = defaultdict(list)
    for id, name, url in conn.execute(
            "SELECT id, name, props ->> 'url' FROM kg_node WHERE props ? 'url'").fetchall():
        pages[url].append((id, name))
    made = {}
    for url, chunk_id, page_id, version, text, target in conn.execute(LINKS).fetchall():
        for src, src_name in pages.get(url, []):
            for dst, dst_name in pages.get(target, []):
                if src == dst:
                    continue
                edge_id = conn.execute(SAVE_EDGE, ("REFERS_TO", src, dst,
                                                   Jsonb({}))).fetchone()[0]
                conn.execute(SAVE_LINK_EVIDENCE, (edge_id, page_id, version, chunk_id, url,
                                                  text))
                made.setdefault((src, dst), (src_name, dst_name, text, url))
    return list(made.values())


def resolve(conn):
    """Rules 3 then 2 over the whole graph, in the caller's transaction. Safe to run twice:
    the second run finds nothing to merge and no new link. Returns (merges, links)."""
    merges = merge_loose(conn)
    return merges, link_pages(conn)


# Rule 1's merges: names stored under a node whose own name differs by more than case (a
# merge made as the node was stored, so only kg_alias shows it).
RULE_1 = """
SELECT a.alias, n.name, n.type FROM kg_alias a JOIN kg_node n ON n.id = a.node_id
WHERE lower(a.alias) <> lower(n.name) ORDER BY a.node_id, a.alias
"""


def rule_1_rows(conn, n=10, seed=1):
    pick = random.Random(seed)
    found = conn.execute(RULE_1).fetchall()
    return [("1 exact", alias, name, type) for alias, name, type in
            pick.sample(found, min(n, len(found)))]


def write_merge_check(merges, links, rule_1=(), n=10, seed=1):
    """graph/merge_check.csv: n rule-3 merges, n links whose words differ from the page
    they link to, and the rule-1 rows given (rule_1_rows), picked at
    random (a fixed seed, so a re-run gives the same rows), for marking by hand."""
    pick = random.Random(seed)
    differ = [link for link in links if words(link[2]) != words(link[1])]
    rows = ([("3 merge", a, b, type) for type, a, b in pick.sample(merges, min(n, len(merges)))]
            + [("2 link", text, linked, f"on {page}") for page, linked, text, _ in
               pick.sample(differ, min(n, len(differ)))])
    rows += list(rule_1)
    with MERGE_CHECK.open("w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        # A link row asks whether merging the link's words into the page would be right.
        out.writerow(["rule", "name", "joined to", "note", "same thing? (y/n)"])
        out.writerows(row + ("",) for row in rows)
    return len(rows)


def main():
    argparse.ArgumentParser(description=__doc__.split("\n")[0]).parse_args()
    with connect() as conn:
        create_tables(conn)
        with conn.transaction():
            merges, links = resolve(conn)
        print(f"rule 3: {len(merges)} merges; rule 2: {len(links)} REFERS_TO edges")


if __name__ == "__main__":
    main()
