"""Graph extraction: turn chunks into the knowledge graph's nodes and edges.

One extract job per large chunk. A worker sends the chunk to the LLM with the ontology
(prompts/extract.md; the types are in graph/ontology.md) and gets back edges in a fixed
JSON shape. Code then checks each edge on its own: its type, the types at its ends, and
that its span is in the chunk. A bad edge is logged in extraction_rejects and the rest are
kept. Each kept edge, its two end nodes and their names (aliases) are stored with evidence:
the chunk, page, version, URL and span.

Identity, applied as nodes are stored: a node's key is its normalised name (normalise_name),
and a recipe's key starts with its site ('wikibooks:teriyaki sauce'). So "Mirin" in one
chunk and "mirin" in another reach the same node, and a recipe named in another recipe's
text reaches the node of its own page. A recipe page's own node comes from Phase 1's
fields (title, URL, times, servings), not from the LLM.

The model's reply is cached by chunk text, model and prompt version (extraction_cache):
the same text, in another page version or a re-run, is never sent again. Each job records
the prompt version it was queued for, and a chunk counts as queued only for that version:
after a prompt or settings change, the commands below queue every chunk again by themselves.

Updates: when a page gets a new version, its chunk job deletes the older versions' evidence,
then the edges and nodes left with none (drop_old_evidence), and queues extraction of the
new chunks; unchanged text comes from the cache. An extract job for a version already
replaced stores nothing (replaced), so a job still queued can't bring old evidence back.

Run from the repo root:
  python -m scraper.kg_extract --questions 17-25   chunks of those questions' pages (a trial)
  python -m scraper.kg_extract --limit N           at most N jobs
  python -m scraper.kg_extract                     every current large chunk not yet queued
  python -m scraper.kg_extract --rebuild           the graph again from the cache: no model calls,
                                                   then entity resolution (scraper/kg_resolve.py)
"""
import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Literal

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, ValidationError

from scraper import models
from scraper.answer import normalise
from scraper.db import connect, create_tables
from scraper.models import Permanent
from scraper.queue import enqueue

HOST = "anthropic:bulk"  # bulk, not interactive: answers never wait behind extraction
SETTING = "large"  # an edge needs both ends and the words linking them in one chunk
MAX_TOKENS = 4000  # per reply; the trial's longest was 1,650 (with thinking), one ran past 2,000
THINKING = "disabled"  # copying relations out of text: thinking cost ~60% of output tokens
PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "extract.md"
QUESTIONS = Path(__file__).resolve().parent.parent / "eval" / "questions.json"

NodeType = Literal["Recipe", "Ingredient", "Technique", "Equipment", "Cuisine"]
EdgeType = Literal["USES", "HAS_COMPONENT", "SUBSTITUTE_FOR", "MADE_FROM", "VARIETY_OF",
                   "USES_TECHNIQUE", "USES_EQUIPMENT", "FROM_CUISINE"]
# Each edge type's allowed (from, to) node types: graph/ontology.md.
ENDS = {
    "USES": ("Recipe", "Ingredient"),
    "HAS_COMPONENT": ("Recipe", "Recipe"),
    "SUBSTITUTE_FOR": ("Ingredient", "Ingredient"),
    "MADE_FROM": ("Ingredient", "Ingredient"),
    "VARIETY_OF": ("Ingredient", "Ingredient"),
    "USES_TECHNIQUE": ("Recipe", "Technique"),
    "USES_EQUIPMENT": ("Recipe", "Equipment"),
    "FROM_CUISINE": ("Recipe", "Cuisine"),
}
SUBJECT_TYPES = ["Ingredient", "Technique", "Equipment", "Cuisine", "none"]


class Edge(BaseModel):
    type: EdgeType
    from_: str = Field(alias="from")
    from_type: NodeType
    to: str
    to_type: NodeType
    amount: str
    span: str


class Reply(BaseModel):
    subject_type: Literal["Ingredient", "Technique", "Equipment", "Cuisine", "none"]
    edges: list[dict]  # each checked on its own (Edge), so one bad edge loses only itself


def string_enum(values):
    return {"type": "string", "enum": list(values)}


NODE_TYPES = list(NodeType.__args__)
SCHEMA = {
    "type": "object",
    "properties": {
        "subject_type": string_enum(SUBJECT_TYPES),
        "edges": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "type": string_enum(ENDS),
                "from": {"type": "string"},
                "from_type": string_enum(NODE_TYPES),
                "to": {"type": "string"},
                "to_type": string_enum(NODE_TYPES),
                "amount": {"type": "string"},
                "span": {"type": "string"},
            },
            "required": ["type", "from", "from_type", "to", "to_type", "amount", "span"],
            "additionalProperties": False,
        }},
    },
    "required": ["subject_type", "edges"],
    "additionalProperties": False,
}


# --- names ---

# An amount at the start of a name: "3", "1/4 cup", "250 g of", "a pinch of". A unit is
# only removed after a number or "a": "cloves" alone is the spice.
UNIT = (r"(?:cups?|tbsps?|tablespoons?|tsps?|teaspoons?|g|gr|grams?|kg|ml|l|litres?|liters?"
        r"|oz|ounces?|lbs?|pounds?|pinch(?:es)?|handfuls?|cans?|cloves?)\b\.?")
AMOUNT = re.compile(rf"^(?:\d[\d.,/\s-]*\s*(?:{UNIT}\s*)?|(?:a|an|one)\s+{UNIT}\s*)(?:of\s+)?")
ARTICLE = re.compile(r"^(?:the|a|an)\s+")
# Plurals that the simple rules below would get wrong.
SINGULAR = {"chilies": "chili", "chillies": "chilli", "leaves": "leaf", "loaves": "loaf",
            "halves": "half", "molasses": "molasses", "asparagus": "asparagus",
            "hummus": "hummus", "couscous": "couscous", "swiss": "swiss", "grits": "grits"}


def singular(word):
    if word in SINGULAR:
        return SINGULAR[word]
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"  # berries -> berry
    if word.endswith("oes"):
        return word[:-2]  # tomatoes -> tomato
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 3:
        return word[:-1]
    return word


def normalise_name(name, amounts=True):
    """The identity form of a name: lower case, accents stripped, parenthesised notes and
    (if amounts) a leading amount removed, punctuation squeezed, the last word made
    singular. "3 Ají Amarillos (fresh)" -> "aji amarillo". Recipe titles keep their
    numbers: "1-2-3-4 Cake" is a name, not an amount."""
    text = unicodedata.normalize("NFKD", name)  # also turns "¼" into "1⁄4"
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"[^\w\s/.,'&-]", " ", text)  # "1⁄4" -> "1 4": still a number for AMOUNT
    if amounts:
        text = AMOUNT.sub("", text.strip())
    text = ARTICLE.sub("", text)
    words = re.sub(r"[^\w\s&'-]", " ", text).split()
    if words:
        words[-1] = singular(words[-1])
    return " ".join(words)


def node_key(node_type, name, site):
    """A node's identity: a recipe is one per site and title; anything else one per name."""
    if node_type == "Recipe":
        key = normalise_name(name, amounts=False)
        return f"{site}:{key}" if key else ""
    return normalise_name(name)


# --- the prompt and the model ---

def prompt_version():
    """A hash of the prompt template and the request settings: editing the prompt, or
    turning thinking on or off, misses the cache by itself."""
    settings = f"thinking={THINKING}".encode()
    return hashlib.sha256(PROMPT.read_bytes() + settings).hexdigest()[:12]


CHUNK_FIELDS = """c.id, c.text, c.content_hash, c.site, c.source_url, c.page_id,
       c.document_version, v.title, v.doc_type, v.recipe"""
CHUNK = f"""
SELECT {CHUNK_FIELDS}
FROM chunks c JOIN document_versions v ON v.id = c.version_id
WHERE c.id = %s
"""

CACHED = """
SELECT result FROM extraction_cache
WHERE chunk_hash = %s AND model = %s AND prompt_version = %s
"""

SAVE_REPLY = """
INSERT INTO extraction_cache (chunk_hash, model, prompt_version, result)
VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING
"""


def prompt(chunk):
    return (PROMPT.read_text(encoding="utf-8")
            .replace("{site}", chunk["site"]).replace("{title}", chunk["title"])
            .replace("{kind}", chunk["doc_type"]).replace("{text}", chunk["text"]))


def extract(conn, chunk_id, job_id=None):
    """(chunk, reply, from_cache) for one chunk: the model's reply, from the cache when
    this text was sent before with this model and prompt. No transaction is held while
    the model works."""
    with conn.cursor(row_factory=dict_row) as cur:
        chunk = cur.execute(CHUNK, (chunk_id,)).fetchone()
    if chunk is None:
        raise Permanent(f"no chunk {chunk_id}")
    row = conn.execute(CACHED, (chunk["content_hash"], models.llm_model(),
                                prompt_version())).fetchone()
    if row is not None:
        return chunk, row[0], True
    reply = models.complete(conn, prompt(chunk), "extract", SCHEMA, max_tokens=MAX_TOKENS,
                            job_id=job_id, thinking=THINKING)
    return chunk, reply, False


def save_reply(conn, chunk, reply):
    conn.execute(SAVE_REPLY, (chunk["content_hash"], models.llm_model(), prompt_version(),
                              Jsonb(reply)))


# --- checking and storing ---

# Names the model writes when it has none to give, the node types' own names among them.
PLACEHOLDERS = {"none", "n/a", "na", "unknown", "null", "not stated",
                "recipe", "ingredient", "technique", "equipment", "cuisine"}


def problem(edge, chunk):
    """Why the edge must be rejected, or None if it's valid."""
    want = ENDS[edge.type]
    if (edge.from_type, edge.to_type) != want:
        return f"{edge.type} must be {want[0]} -> {want[1]}"
    if not normalise(edge.span).strip():  # "" is in every text: checked first
        return "empty span"
    if normalise(edge.span) not in normalise(chunk["text"]):
        return "span not in chunk"
    ends = (node_key(edge.from_type, edge.from_, ""), node_key(edge.to_type, edge.to, ""))
    names = [key.split(":", 1)[-1] if type == "Recipe" else key
             for type, key in zip((edge.from_type, edge.to_type), ends)]
    if not all(names) or any(name in PLACEHOLDERS for name in names):
        return "empty name"
    if ends[0] == ends[1]:
        return "both ends are the same"
    # A reference page is about an ingredient, technique or piece of equipment. The model
    # sometimes calls the page's subject a Recipe so an edge fits (Iru FROM_CUISINE
    # Nigerian; Cooking Sugar USES_TECHNIQUE Soft Ball), even when told not to.
    if chunk["doc_type"] == "reference":
        title = normalise_name(chunk["title"], amounts=False)
        for node_type, name in ((edge.from_type, edge.from_), (edge.to_type, edge.to)):
            if node_type == "Recipe" and normalise_name(name, amounts=False) == title:
                return "a reference page's subject is not a Recipe"
    return None


SAVE_NODE = """
INSERT INTO kg_node (type, key, name, props) VALUES (%s, %s, %s, %s)
ON CONFLICT (type, key) DO UPDATE SET props = kg_node.props || EXCLUDED.props
RETURNING id
"""
SAVE_ALIAS = "INSERT INTO kg_alias (node_id, alias) VALUES (%s, %s) ON CONFLICT DO NOTHING"
SAVE_EDGE = """
INSERT INTO kg_edge (type, src_id, dst_id, props) VALUES (%s, %s, %s, %s)
ON CONFLICT (type, src_id, dst_id, props) DO UPDATE SET type = EXCLUDED.type
RETURNING id
"""
SAVE_EVIDENCE = """
INSERT INTO kg_evidence (node_id, edge_id, document_id, document_version, chunk_id,
                         source_url, span)
VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
"""
SAVE_REJECT = """
INSERT INTO extraction_rejects (chunk_id, job_id, reason, item) VALUES (%s, %s, %s, %s)
ON CONFLICT (chunk_id, reason, item) DO NOTHING
"""
RECIPE_FIELDS = ["total_min", "prep_min", "cook_min", "servings"]


def save_node(conn, chunk, node_type, name, span, props=None):
    """Store a node (or find it by its key), its name as an alias, and evidence. Its id."""
    node_id = conn.execute(SAVE_NODE, (node_type, node_key(node_type, name, chunk["site"]),
                                       name.strip(), Jsonb(props or {}))).fetchone()[0]
    conn.execute(SAVE_ALIAS, (node_id, name.strip()))
    save_evidence(conn, chunk, span, node_id=node_id)
    return node_id


def save_evidence(conn, chunk, span, node_id=None, edge_id=None):
    conn.execute(SAVE_EVIDENCE, (node_id, edge_id, chunk["page_id"], chunk["document_version"],
                                 chunk["id"], chunk["source_url"], span))


def page_node(conn, chunk, subject_type):
    """The node of the page the chunk is from: a recipe from Phase 1's fields; a
    reference page named by its title, with the type the model gave (none: no node)."""
    if chunk["doc_type"] == "recipe":
        recipe = chunk["recipe"] or {}
        props = {"url": chunk["source_url"], "site": chunk["site"]} | {
            k: recipe[k] for k in RECIPE_FIELDS if recipe.get(k) is not None}
        return save_node(conn, chunk, "Recipe", chunk["title"], chunk["title"], props)
    if subject_type != "none":
        return save_node(conn, chunk, subject_type, chunk["title"], chunk["title"],
                         {"url": chunk["source_url"]})
    return None


def store_graph(conn, chunk, reply, job_id=None):
    """Check the reply's edges and store the valid ones, with their end nodes, aliases
    and evidence; log the rest. Returns (stored, rejected). Safe to run twice."""
    parsed = Reply.model_validate(reply)
    page_node(conn, chunk, parsed.subject_type)
    stored = rejected = 0
    for item in parsed.edges:
        try:
            edge = Edge.model_validate(item)
            reason = problem(edge, chunk)
        except ValidationError as e:
            reason = f"invalid: {e.errors()[0]['loc']} {e.errors()[0]['msg']}"
        if reason:
            conn.execute(SAVE_REJECT, (chunk["id"], job_id, reason, Jsonb(item)))
            rejected += 1
            continue
        src = save_node(conn, chunk, edge.from_type, edge.from_, edge.span)
        dst = save_node(conn, chunk, edge.to_type, edge.to, edge.span)
        amount = edge.amount.strip() if edge.type == "USES" else ""
        props = {"amount": amount} if amount else {}
        edge_id = conn.execute(SAVE_EDGE, (edge.type, src, dst, Jsonb(props))).fetchone()[0]
        save_evidence(conn, chunk, edge.span, edge_id=edge_id)
        stored += 1
    return stored, rejected


# --- updates: a page's new version replaces the old one's graph rows ---

# The page row is the lock that orders a chunk job's cleanup (FOR UPDATE) against an
# extract job of the same page (FOR SHARE, in replaced): whichever comes second sees the
# first one's work, so old evidence is never stored after the cleanup has run.
LOCK_PAGE = "SELECT 1 FROM pages WHERE id = %s FOR UPDATE"
OLD_EVIDENCE = """
DELETE FROM kg_evidence WHERE document_id = %s AND document_version < %s
RETURNING node_id, edge_id
"""
ORPHAN_EDGES = """
DELETE FROM kg_edge e WHERE e.id = ANY(%s)
  AND NOT EXISTS (SELECT 1 FROM kg_evidence v WHERE v.edge_id = e.id)
RETURNING src_id, dst_id
"""
# A node is kept while an edge still touches it: another page's REFERS_TO edge has its
# evidence on that other page, and deleting the node would delete the edge with it (CASCADE).
ORPHAN_NODES = """
DELETE FROM kg_node n WHERE n.id = ANY(%s)
  AND NOT EXISTS (SELECT 1 FROM kg_evidence v WHERE v.node_id = n.id)
  AND NOT EXISTS (SELECT 1 FROM kg_edge e WHERE e.src_id = n.id OR e.dst_id = n.id)
"""


def drop_old_evidence(conn, version_id):
    """Delete the evidence of the page's versions before this one, then the edges left
    with no evidence, then those edges' ends and the other nodes that lost evidence, if
    nothing holds them any more. Only rows the page had a hand in are looked at; an edge
    another page also states keeps that page's evidence and stays. Returns (evidence rows,
    edges, nodes) deleted."""
    page_id, version = conn.execute(
        "SELECT page_id, version FROM document_versions WHERE id = %s", (version_id,)).fetchone()
    conn.execute(LOCK_PAGE, (page_id,))
    gone = conn.execute(OLD_EVIDENCE, (page_id, version)).fetchall()
    edge_ids = sorted({edge for _, edge in gone if edge is not None})
    node_ids = {node for node, _ in gone if node is not None}
    ends = conn.execute(ORPHAN_EDGES, (edge_ids,)).fetchall() if edge_ids else []
    node_ids |= {node for pair in ends for node in pair}
    nodes = conn.execute(ORPHAN_NODES, (sorted(node_ids),)).rowcount if node_ids else 0
    return len(gone), len(ends), nodes


REPLACED = """
SELECT EXISTS (SELECT 1 FROM document_versions v
               WHERE v.page_id = c.page_id AND v.version > c.document_version)
FROM chunks c WHERE c.id = %s
"""
LOCK_CHUNK_PAGE = """
SELECT 1 FROM pages p JOIN chunks c ON c.page_id = p.id WHERE c.id = %s FOR SHARE OF p
"""


def replaced(conn, chunk_id, lock=False):
    """True if the chunk's page has a newer version than the chunk's. With lock (inside
    the transaction that stores the graph), the page row is held until it commits, so a
    new version's cleanup (drop_old_evidence) waits for it rather than running in between."""
    if lock:
        conn.execute(LOCK_CHUNK_PAGE, (chunk_id,))
    row = conn.execute(REPLACED, (chunk_id,)).fetchone()
    return row is not None and row[0]  # no chunk: False, and extract() says so


# --- rebuilding from the cache ---

# Current large chunks whose text has a cached reply for this model and prompt version.
REPLAY = f"""
SELECT {CHUNK_FIELDS}, x.result
FROM chunks c JOIN current_versions v ON v.id = c.version_id
JOIN extraction_cache x ON x.chunk_hash = c.content_hash
                       AND x.model = %s AND x.prompt_version = %s
WHERE c.setting = %s
ORDER BY c.id
"""


def rebuild(conn):
    """Empty the graph and store it again from the cached replies of the current prompt
    version, under the current checks: no model calls. For when the checks or the
    storing rules change. Returns (chunks, edges stored, rejected)."""
    chunks = stored = rejected = 0
    with conn.transaction():
        conn.execute("TRUNCATE kg_evidence, kg_alias, kg_edge, kg_node, extraction_rejects"
                     " RESTART IDENTITY")
        with conn.cursor(row_factory=dict_row) as cur:
            rows = cur.execute(REPLAY, (models.llm_model(), prompt_version(), SETTING)).fetchall()
        for row in rows:
            reply = row.pop("result")
            edges, rejects = store_graph(conn, row, reply)
            chunks, stored, rejected = chunks + 1, stored + edges, rejected + rejects
    return chunks, stored, rejected


# --- queueing ---

# Current large chunks (optionally only some pages') that no extract job has been given
# for this prompt version. A job that went dead isn't queued again by every run (a chunk
# that always fails would be paid for each time): retry it from the dead-letter queue.
NOT_QUEUED = """
SELECT c.id FROM chunks c JOIN current_versions v ON v.id = c.version_id
WHERE c.setting = %(setting)s
  AND (%(urls)s::text[] IS NULL OR c.source_url = ANY(%(urls)s))
  AND NOT EXISTS (SELECT 1 FROM jobs j
                  WHERE j.kind = 'extract'
                    AND (j.payload ->> 'chunk_id')::int = c.id
                    AND j.payload ->> 'prompt_version' = %(version)s)
ORDER BY c.id
"""


def queue_extracts(conn, chunk_ids):
    version = prompt_version()
    for chunk_id in chunk_ids:
        enqueue(conn, "extract", HOST, {"chunk_id": chunk_id, "prompt_version": version})
    return len(chunk_ids)


def queue_version_extracts(conn, version_id):
    """Queue an extract job for each of one version's large chunks. Returns how many. A
    chunk whose text was extracted before is answered from the cache, without a model call."""
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM chunks WHERE version_id = %s AND setting = %s ORDER BY position",
        (version_id, SETTING)).fetchall()]
    return queue_extracts(conn, ids)


def question_urls(spec):
    """The source URLs of the questions in spec, e.g. '17-25' or '22'."""
    first, _, last = spec.partition("-")
    wanted = range(int(first), int(last or first) + 1)
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    return sorted({url for q in questions if q["id"] in wanted for url in q["source_urls"]})


def queue_missing(conn, urls=None, limit=None):
    """Queue extract jobs for current large chunks not queued for this prompt version
    (of urls' pages, if given); at most limit. Returns how many."""
    ids = [r[0] for r in conn.execute(NOT_QUEUED, {
        "setting": SETTING, "urls": urls, "version": prompt_version()}).fetchall()]
    return queue_extracts(conn, ids[:limit])


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--questions", help="only the pages of these questions, e.g. 17-25")
    parser.add_argument("--limit", type=int, help="queue at most N jobs")
    parser.add_argument("--rebuild", action="store_true",
                        help="empty the graph and store it again from the cache (no model calls),"
                             " then resolve entities (scraper/kg_resolve.py)")
    parser.add_argument("--check", action="store_true",
                        help="with --rebuild: write graph/merge_check.csv, 20 rows to mark")
    args = parser.parse_args()
    with connect() as conn:
        create_tables(conn)
        if args.rebuild:
            from scraper.kg_resolve import (  # it imports this module
                resolve,
                rule_1_rows,
                write_merge_check,
            )
            with conn.transaction():  # one transaction: the graph is never seen half-built
                chunks, stored, rejected = rebuild(conn)
                merges, links = resolve(conn)
            print(f"rebuilt from {chunks} cached replies: {stored} edges, {rejected} rejected;"
                  f" {len(merges)} merges, {len(links)} REFERS_TO edges")
            if args.check:
                rows = write_merge_check(merges, links, rule_1_rows(conn))
                print(f"wrote {rows} rows to graph/merge_check.csv")
            return
        urls = question_urls(args.questions) if args.questions else None
        print(f"queued {queue_missing(conn, urls, args.limit)} extract jobs")


if __name__ == "__main__":
    main()
