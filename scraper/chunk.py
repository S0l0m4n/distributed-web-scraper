"""Split a document into chunks for retrieval: pieces small enough to be about one thing,
each starting with a line saying where it comes from ("Banana Bread > Ingredients").

Works on a version's stored blocks (dicts, as in document_versions.blocks):
  1. Every heading starts a section; its path is the headings above it, by level.
  2. Neighbouring sections under the same heading (not just the title) are merged while
     they fit in max_tokens; the chunk's path is the part of their paths they share, and
     each section's own heading stays in the text. Text right under the title (a story
     before the first heading) merges only with more of the same.
  3. A section too big for one chunk is split between blocks, then between list items,
     table rows (each part repeats the header row) or sentences, then words.
  4. A recipe also gets a "recipe details" chunk from its fields (times, servings, tags):
     on some sites those values appear only in the fields, not in the text.
"""
import hashlib
import re
from dataclasses import dataclass

from scraper.db import connect, create_tables
from scraper.models import Permanent

# The two chunk sizes compared in the evaluation: the most tokens a chunk may have.
SETTINGS = {"small": 200, "large": 600}
SEP = " > "
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass
class Chunk:
    heading_path: str  # "Title > Section > Subsection"
    text: str          # starts with the heading path, then the content
    token_count: int


def tokens(text):
    """Estimated token count: about 4 characters per token for English. Only decides
    where to cut; the embedding provider reports the real count of what it reads."""
    return (len(text) + 3) // 4


# --- blocks to text ---

def table_lines(block):
    """(header line or None, row lines): cells joined by " | "."""
    header = " | ".join(block["header"]) if block.get("header") else None
    return header, [" | ".join(row) for row in block["rows"]]


def list_lines(block):
    if block["ordered"]:
        return [f"{i}. {item}" for i, item in enumerate(block["items"], 1)]
    return [f"- {item}" for item in block["items"]]


def block_text(block):
    if block["type"] == "list":
        return "\n".join(list_lines(block))
    if block["type"] == "table":
        header, rows = table_lines(block)
        return "\n".join(([header] if header else []) + rows)
    return block["text"]


def sections(title, blocks):
    """[(path, [block, ...])] in page order: one per heading that has content under it.
    path is a list of headings, starting with the title. Images are left out."""
    found = []
    stack = []  # (level, text) of the headings above the current block
    current = None
    for block in blocks:
        if block["type"] == "heading":
            level, text = block["level"], block["text"]
            stack = [(lv, t) for lv, t in stack if lv < level]
            # The title is always first. A level-1 heading is the page title (Wikibooks
            # spells it "Cookbook:Title"); a recipe card may repeat it lower down.
            if level > 1 and text.strip().lower() != title.strip().lower():
                stack.append((level, text))
            current = None
            continue
        if block["type"] == "image":
            continue
        if current is None:
            current = ([title] + [t for _, t in stack], [])
            found.append(current)
        current[1].append(block)
    return found


# --- splitting text to fit ---

def pack(pieces, budget, sep="\n"):
    """Join pieces (each within budget) into as few strings within budget as possible."""
    out = []
    for piece in pieces:
        if out and tokens(out[-1] + sep + piece) <= budget:
            out[-1] += sep + piece
        else:
            out.append(piece)
    return out


def split_words(text, budget):
    return pack(text.split(), budget, sep=" ")


def split_sentences(text, budget):
    pieces = []
    for sentence in SENTENCE_END.split(text):
        pieces += [sentence] if tokens(sentence) <= budget else split_words(sentence, budget)
    return pack(pieces, budget, sep=" ")


def split_lines(lines, budget):
    pieces = []
    for line in lines:
        pieces += [line] if tokens(line) <= budget else split_sentences(line, budget)
    return pack(pieces, budget)


def split_block(block, budget):
    """A block's text in pieces, each within budget."""
    if block["type"] == "list":
        return split_lines(list_lines(block), budget)
    if block["type"] == "table":
        header, rows = table_lines(block)
        if header is None:
            return split_lines(rows, budget)
        # Every part starts with the header row, so its columns still have names.
        return [header + "\n" + part
                for part in split_lines(rows, budget - tokens(header + "\n"))]
    return split_sentences(block["text"], budget)


def section_parts(path, blocks, max_tokens):
    """A section's text in parts that each fit in one chunk under its own path."""
    budget = max_tokens - tokens(SEP.join(path) + "\n")
    pieces = []
    for block in blocks:
        text = block_text(block)
        pieces += [text] if tokens(text) <= budget else split_block(block, budget)
    return [(path, text) for text in pack(pieces, budget)]


# --- assembling chunks ---

def shared_path(paths):
    common = paths[0]
    for path in paths[1:]:
        n = 0
        while n < min(len(common), len(path)) and common[n] == path[n]:
            n += 1
        common = common[:n]
    return common


def render(parts):
    """One chunk from (path, text) parts: the shared path first, then each part under
    the rest of its own path."""
    common = shared_path([path for path, _ in parts])
    lines = [SEP.join(common)]
    for path, text in parts:
        if path[len(common):]:
            lines.append(SEP.join(path[len(common):]))
        lines.append(text)
    text = "\n".join(lines)
    return Chunk(SEP.join(common), text, tokens(text))


def facts_lines(recipe):
    """The recipe fields as "Name: value" lines, leaving out ingredients and steps
    (those are in the page text)."""
    lines = []
    for key, name in [("total_min", "Total time"), ("prep_min", "Prep time"),
                      ("cook_min", "Cook time")]:
        if recipe.get(key) is not None:
            lines.append(f"{name}: {recipe[key]} min")
    for key, name in [("servings", "Servings"), ("category", "Category"), ("cuisine", "Cuisine")]:
        if recipe.get(key):
            lines.append(f"{name}: {recipe[key]}")
    if recipe.get("tags"):
        lines.append("Tags: " + ", ".join(recipe["tags"]))
    for key, value in (recipe.get("extra") or {}).items():
        lines.append(f"{key}: {value}")
    return lines


def mergeable(group, part, max_tokens):
    """Whether part can join the chunk being built from group: it fits, and they're about
    the same thing. Sharing only the title isn't enough: Ingredients and Method are both
    under it, and stay apart."""
    paths = [path for path, _ in group] + [part[0]]
    shared = shared_path(paths)
    same_topic = len(shared) > 1 or all(len(path) == 1 for path in paths)
    return same_topic and render(group + [part]).token_count <= max_tokens


def chunk_document(title, blocks, recipe, max_tokens):
    """A document's chunks, in order. blocks and recipe as stored in document_versions
    (recipe None for a reference); max_tokens: the most tokens a chunk may have."""
    parts = []
    for path, section_blocks in sections(title, blocks):
        parts += section_parts(path, section_blocks, max_tokens)

    chunks = []
    group = []
    for part in parts:
        if group and not mergeable(group, part, max_tokens):
            chunks.append(render(group))
            group = []
        group.append(part)
    if group:
        chunks.append(render(group))

    if recipe is not None and (lines := facts_lines(recipe)):
        path = [title, "Recipe details"]
        budget = max_tokens - tokens(SEP.join(path) + "\n")
        chunks += [render([(path, text)]) for text in split_lines(lines, budget)]
    return chunks


# --- storing chunks ---

VERSION = """
SELECT v.title, v.blocks, v.recipe, v.page_id, v.version, p.url, p.site
FROM document_versions v JOIN pages p ON p.id = v.page_id
WHERE v.id = %s
"""

SAVE_CHUNK = """
INSERT INTO chunks (version_id, page_id, document_version, source_url, site, setting,
                    position, heading_path, text, content_hash, token_count)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (version_id, setting, position) DO NOTHING
"""


def store_chunks(conn, version_id):
    """Chunk one document version in every setting and store the chunks. Returns how
    many were new: 0 if they were already stored (a chunk job that ran twice)."""
    row = conn.execute(VERSION, (version_id,)).fetchone()
    if row is None:
        raise Permanent(f"no document version {version_id}")
    title, blocks, recipe, page_id, version, url, site = row
    added = 0
    for setting, max_tokens in SETTINGS.items():
        for position, chunk in enumerate(chunk_document(title, blocks, recipe, max_tokens)):
            content_hash = hashlib.sha256(chunk.text.encode("utf-8")).hexdigest()
            added += conn.execute(SAVE_CHUNK, (
                version_id, page_id, version, url, site, setting, position,
                chunk.heading_path, chunk.text, content_hash, chunk.token_count,
            )).rowcount
    return added


# A chunk job for every current version that has never had one (and no chunks). Not
# "every version without chunks": a page with no text (a category page) never gets any,
# and would be queued again on every run. A dead chunk job is retried from the DLQ.
QUEUE_MISSING = """
INSERT INTO jobs (kind, host, payload)
SELECT 'chunk', 'local', jsonb_build_object('version_id', v.id)
FROM current_versions v
WHERE NOT EXISTS (SELECT 1 FROM chunks c WHERE c.version_id = v.id)
  AND NOT EXISTS (SELECT 1 FROM jobs j
                  WHERE j.kind = 'chunk' AND (j.payload ->> 'version_id')::int = v.id)
"""


def queue_missing(conn):
    """Queue chunk jobs for the current versions that never had one. Returns how many."""
    return conn.execute(QUEUE_MISSING).rowcount


def main():
    """`python -m scraper.chunk`: chunk every current document not chunked yet. New
    versions are queued for chunking when they're saved; this catches up the rest."""
    with connect() as conn:
        create_tables(conn)
        print(f"queued {queue_missing(conn)} chunk jobs")


if __name__ == "__main__":
    main()
