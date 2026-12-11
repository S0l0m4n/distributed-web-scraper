"""Looking at the knowledge graph: find a node by name, and the subgraph around it with the
pages that state each edge. For the API's graph endpoints and the UI's Graph page; answering
questions from the graph is scraper/graph_retrieve.py.
"""
from psycopg.rows import dict_row

from scraper.graph_retrieve import walk
from scraper.kg_extract import normalise_name

# One node as the API shows it. A recipe's key starts with its site ("wikibooks:ager soup").
NODE_COLUMNS = """n.id, n.type, n.name, n.props ->> 'url' AS url,
       CASE WHEN n.type = 'Recipe' THEN split_part(n.key, ':', 1) END AS site"""

# Nodes with the words anywhere in their name, in a name a page used (kg_alias), or, once
# normalised ("Ají" -> "aji"), in their key. position() rather than LIKE: a typed % or _ is
# an ordinary character. A node with exactly that name comes first, then the best connected.
FIND = f"""
WITH named AS (
    SELECT id, regexp_replace(key, CASE WHEN type = 'Recipe' THEN '^[^:]*:' ELSE '^$' END, '')
               AS key FROM kg_node
),
found AS (
    SELECT n.id, n.key = %(key)s OR EXISTS (
               SELECT 1 FROM kg_alias a WHERE a.node_id = n.id AND lower(a.alias) = lower(%(q)s)
           ) AS exact
    FROM named n
    WHERE (%(key)s <> '' AND position(%(key)s IN n.key) > 0)
       OR EXISTS (SELECT 1 FROM kg_alias a
                  WHERE a.node_id = n.id AND position(lower(%(q)s) IN lower(a.alias)) > 0)
)
SELECT {NODE_COLUMNS},
       (SELECT count(*) FROM kg_edge e WHERE n.id IN (e.src_id, e.dst_id)) AS edges
FROM found f JOIN kg_node n ON n.id = f.id
ORDER BY f.exact DESC, edges DESC, n.name, n.id
LIMIT %(limit)s
"""

NODES = f"SELECT {NODE_COLUMNS} FROM kg_node n WHERE n.id = ANY(%s)"
EDGES = """
SELECT id, type, src_id AS "from", dst_id AS "to", props ->> 'amount' AS amount
FROM kg_edge WHERE id = ANY(%s) ORDER BY id
"""
EVIDENCE = """
SELECT DISTINCT edge_id, source_url AS url, document_id AS page_id, span
FROM kg_evidence WHERE edge_id = ANY(%s) ORDER BY edge_id, url, span
"""


def find_nodes(conn, q, limit=20):
    """Nodes whose name has q in it, best match first."""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(FIND, {"q": q.strip(), "key": normalise_name(q),
                                  "limit": limit}).fetchall()


def neighborhood(conn, node_id, depth=1, limit=None):
    """The nodes within depth hops of one node, the edges walked to reach them, and each
    edge's evidence. A hub is shown but not walked through, unless it is the start.

    limit: at most this many neighbours, nearest first; at the same distance, those joined
    by a fact (USES, ...) before those only linked (REFERS_TO). total counts them all.
    Returns None if there's no such node."""
    hops, edge_hops = walk(conn, [node_id], depth)
    with conn.cursor(row_factory=dict_row) as cur:
        nodes = {n["id"]: n for n in cur.execute(NODES, (list(hops),))}
        if node_id not in nodes:
            return None
        edges = cur.execute(EDGES, (list(edge_hops),)).fetchall()
        by_fact = {end for e in edges if e["type"] != "REFERS_TO" for end in (e["from"], e["to"])}
        near = sorted((n for n in nodes if n != node_id),
                      key=lambda n: (hops[n], n not in by_fact, nodes[n]["name"].lower(), n))
        kept = [node_id, *near[:limit]]
        edges = [e | {"evidence": []} for e in edges if {e["from"], e["to"]} <= set(kept)]
        by_id = {e["id"]: e for e in edges}
        for row in cur.execute(EVIDENCE, (list(by_id),)):
            by_id[row.pop("edge_id")]["evidence"].append(row)
    return {"total": len(near), "nodes": [nodes[n] | {"hop": hops[n]} for n in kept],
            "edges": edges}
