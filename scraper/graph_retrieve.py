"""Graph retrieval: the chunks and facts the knowledge graph gives a question.

1. Entities: the question's runs of 1 to MAX_WORDS words, normalised as node names are,
   matched against node keys, or in lower case against the names pages wrote (aliases).
   The longest match wins and nothing inside it is matched again ("ager soup", not
   "soup"). A hub is never a starting point.
2. Walk: HOPS hops from those nodes along edges in both directions. A hub (more than HUB
   edges pointing at it: salt, Cup) is reached but not walked through, or one common
   ingredient would reach every recipe that uses it.
3. Rank: the chunks behind what was reached (each edge's evidence, and the pages of the
   nodes that have one), by vector distance to the question plus HOP_PENALTY per hop.
   The best chunk of each page the question names in two or more words comes first: it
   starts the chain ("Asian Barbecue Ribs"), while one-word matches are often noise
   ("each", "can").
4. Facts: the reached edges whose evidence is among the sources sent, as lines the model
   reads before the sources: "[3] Asian Barbecue Ribs HAS_COMPONENT Barbecue Rub".

Settings chosen on questions 17-26 (docs/report_notes_phase2.md, "Graph retrieval").
"""
import re

from psycopg.rows import dict_row

from scraper import models
from scraper.kg_extract import SETTING, normalise_name
from scraper.retrieve import CANDIDATE_FILTER, EXCLUDED_SITE, question_hash

MAX_WORDS = 5  # the longest run of question words matched against names
HOPS = 2  # 3 reached four times the nodes and no page the questions needed
HUB = 60  # incoming edges above which a node isn't walked through
HOP_PENALTY = 0.05  # added to a chunk's distance per hop: nearer the question's entities wins
CANDIDATES = 50  # ranked chunks returned
FACTS = 30  # fact lines sent at most
WORD = re.compile(r"[\w'’-]+")

# Nodes by name: by key (a recipe's without its site: "wikibooks:ager soup" -> "ager soup"),
# matched with the normalised words; or by any name a page wrote for them (kg_alias, rule
# 3's merged names included), matched in lower case. With each, its page and how many
# edges point at it.
MATCH = """
WITH found AS (
    SELECT id, regexp_replace(key, '^[^:]*:', '') AS name FROM kg_node
    WHERE type = 'Recipe' AND regexp_replace(key, '^[^:]*:', '') = ANY(%(names)s)
       OR type <> 'Recipe' AND key = ANY(%(names)s)
    UNION
    SELECT node_id, lower(alias) FROM kg_alias WHERE lower(alias) = ANY(%(lowered)s)
)
SELECT f.id, f.name, n.props ->> 'url' AS url,
       (SELECT count(*) FROM kg_edge e WHERE e.dst_id = f.id) AS incoming
FROM found f JOIN kg_node n ON n.id = f.id
"""


def entities(conn, question):
    """The question's entities: [(phrase, node ids, urls)], longest phrases first. A
    phrase is the normalised run of words that matched; urls are its nodes' pages."""
    words = WORD.findall(question)
    runs = []  # (first word, words, normalised, lower case), longest first
    for n in range(min(MAX_WORDS, len(words)), 0, -1):
        for i in range(len(words) - n + 1):
            text = " ".join(words[i:i + n])
            runs.append((i, n, normalise_name(text), text.lower()))
    by_name = {}  # a name it matched -> {node id: its page's URL or None}
    for id, name, url, incoming in conn.execute(MATCH, {
            "names": [r[2] for r in runs if r[2]], "lowered": [r[3] for r in runs]}):
        if incoming <= HUB:
            by_name.setdefault(name, {})[id] = url
    covered, found = set(), []
    for i, n, normalised, lowered in runs:
        nodes = by_name.get(normalised) or by_name.get(lowered)
        span = set(range(i, i + n))
        if nodes and not span <= covered:  # not inside a longer match
            covered |= span
            found.append((normalised or lowered, list(nodes), [u for u in nodes.values() if u]))
    return found


# Every node within HOPS of the seeds, at its fewest hops, and every edge walked, at the
# hop of the node it led to. A seed may start past hop 0 (ranked as further out); it still
# walks HOPS. A hub is reached, but no edge leads on from it; a seed is always walked, hub or
# not (entities() has already left hubs out of a question's seeds).
WALK = """
WITH RECURSIVE incoming AS (
    SELECT dst_id AS id, count(*) AS n FROM kg_edge GROUP BY dst_id
),
step AS (
    SELECT id AS edge_id, src_id AS here, dst_id AS there FROM kg_edge
    UNION ALL
    SELECT id, dst_id, src_id FROM kg_edge
),
walk (node_id, hop, edge_id, start) AS (
    SELECT seed, start, NULL::bigint, start
    FROM unnest(%(seeds)s::bigint[], %(starts)s::int[]) AS s(seed, start)
    UNION
    SELECT s.there, w.hop + 1, s.edge_id, w.start
    FROM walk w JOIN step s ON s.here = w.node_id
    LEFT JOIN incoming i ON i.id = w.node_id
    WHERE w.hop < w.start + %(hops)s AND (w.edge_id IS NULL OR coalesce(i.n, 0) <= %(hub)s)
)
SELECT node_id, hop, edge_id FROM walk
"""


def walk(conn, seeds, hops=HOPS):
    """({node id: fewest hops}, {edge id: fewest hops}) within hops of the seeds. seeds:
    the node ids, or {node id: the hop it starts at}."""
    if not isinstance(seeds, dict):
        seeds = dict.fromkeys(seeds, 0)
    nodes, edges = {}, {}
    for node_id, hop, edge_id in conn.execute(WALK, {
            "seeds": list(seeds), "starts": list(seeds.values()), "hops": hops,
            "hub": HUB}).fetchall():
        nodes[node_id] = min(hop, nodes.get(node_id, hop))
        if edge_id is not None:
            edges[edge_id] = min(hop, edges.get(edge_id, hop))
    return nodes, edges


# The chunks behind the reached edges and nodes, best first: distance to the question,
# plus HOP_PENALTY per hop; the best chunk of each page the question names comes first (its
# other chunks rank on merit, or one page would fill the sources).
RANK = f"""
WITH question AS (
    SELECT embedding AS vector FROM embedding_cache
    WHERE text_hash = %(hash)s AND model = %(model)s AND input_type = 'query'
),
reached_edge AS (SELECT * FROM unnest(%(edges)s::bigint[], %(edge_hops)s::int[]) AS r(id, hop)),
reached_node AS (SELECT * FROM unnest(%(nodes)s::bigint[], %(node_hops)s::int[]) AS r(id, hop)),
candidate AS (
    SELECT v.chunk_id, r.hop FROM kg_evidence v JOIN reached_edge r ON r.id = v.edge_id
    UNION ALL
    SELECT c.id, r.hop FROM reached_node r JOIN kg_node n ON n.id = r.id
    JOIN chunks c ON c.source_url = n.props ->> 'url'
),
best AS (SELECT chunk_id, min(hop) AS hop FROM candidate GROUP BY chunk_id),
scored AS (
    SELECT c.id, c.page_id, c.source_url, c.site, c.document_version, c.heading_path, c.text,
           b.hop, (e.embedding <=> q.vector) + %(penalty)s * b.hop AS score
    FROM best b JOIN chunks c ON c.id = b.chunk_id
    JOIN embedding_cache e ON e.text_hash = c.content_hash AND e.model = %(model)s
                          AND e.input_type = 'document'
    CROSS JOIN question q
    WHERE {CANDIDATE_FILTER}
)
SELECT * FROM (
    SELECT s.*, s.score - CASE WHEN s.source_url = ANY(%(named)s) AND row_number() OVER (
               PARTITION BY s.source_url ORDER BY s.score, s.id) = 1 THEN 1 ELSE 0 END AS rank
    FROM scored s) ranked
ORDER BY rank, id
LIMIT %(candidates)s
"""


def ranked_chunks(conn, question, site=None):
    """(chunks best first, reached edges {id: hop}). The question must be embedded."""
    found = entities(conn, question)
    seeds = {}  # a one-word match counts a hop further out: a weaker anchor than a name
    for name, ids, _ in found:
        for id in ids:
            seeds[id] = min(seeds.get(id, 1), 0 if " " in name else 1)
    if not seeds:
        return [], {}
    nodes, edges = walk(conn, seeds)
    named = [url for name, _, urls in found if " " in name for url in urls]
    with conn.cursor(row_factory=dict_row) as cur:
        chunks = cur.execute(RANK, {
            "hash": question_hash(question), "model": models.embed_model(),
            "edges": list(edges), "edge_hops": list(edges.values()),
            "nodes": list(nodes), "node_hops": list(nodes.values()),
            "penalty": HOP_PENALTY, "named": named, "setting": SETTING, "site": site,
            "excluded": EXCLUDED_SITE, "candidates": CANDIDATES}).fetchall()
    return chunks, edges


FACTS_OF = """
SELECT e.id, e.type, e.props, s.id AS src_id, s.type AS src_type, s.name AS src,
       d.id AS dst_id, d.type AS dst_type, d.name AS dst, v.chunk_id
FROM kg_edge e JOIN kg_node s ON s.id = e.src_id JOIN kg_node d ON d.id = e.dst_id
JOIN kg_evidence v ON v.edge_id = e.id
WHERE e.id = ANY(%s) AND v.chunk_id = ANY(%s)
"""


def facts(conn, edges, sources):
    """(lines, subgraph) for the reached edges stated by one of the sources sent: each
    line numbered by that source, best source first, at most FACTS. subgraph: the lines'
    nodes and edges, for the API."""
    number = {c["id"]: n for n, c in enumerate(sources, 1)}
    rows = conn.execute(FACTS_OF, (list(edges), list(number))).fetchall()
    best = {}  # edge id -> its row, under the best-ranked source that states it
    for row in rows:
        if row[0] not in best or number[row[9]] < number[best[row[0]][9]]:
            best[row[0]] = row
    chosen = sorted(best.values(), key=lambda r: (number[r[9]], r[0]))[:FACTS]
    lines, nodes, links = [], {}, []
    for id, type, props, src_id, src_type, src, dst_id, dst_type, dst, chunk_id in chosen:
        amount = f" ({props['amount']})" if props.get("amount") else ""
        lines.append(f"[{number[chunk_id]}] {src} {type} {dst}{amount}")
        nodes[src_id] = {"id": src_id, "type": src_type, "name": src}
        nodes[dst_id] = {"id": dst_id, "type": dst_type, "name": dst}
        links.append({"type": type, "from": src_id, "to": dst_id, "source": number[chunk_id]})
    return lines, {"nodes": list(nodes.values()), "edges": links}
