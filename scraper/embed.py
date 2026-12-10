"""Embedding chunks: queueing embed jobs in batches, and the cache they fill.

The cache (embedding_cache) is keyed by the text's hash, the model and the input type, and
is also where retrieval finds each chunk's vector (through chunks.content_hash). So the same
text is embedded once: in both chunk sizes, and in every later version of its page.

Run from the repo root: python -m scraper.embed [--limit N]
(embeds the chunks not embedded yet; --limit N queues only N jobs, for a trial run)
"""
import argparse

from scraper import models
from scraper.db import connect, create_tables
from scraper.queue import enqueue

HOST = "voyage:bulk"  # the pseudo-host whose rate limit embed jobs share
MAX_TEXTS = 128  # per request: Voyage's suggested batch size
MAX_TOKENS = 100_000  # per request, estimated: well under Voyage's 320K for voyage-4

# Chunks among %(ids)s whose text isn't cached yet: one row per distinct text.
UNCACHED = """
SELECT DISTINCT ON (c.content_hash) c.id, c.token_count, c.content_hash, c.text
FROM chunks c
WHERE c.id = ANY(%(ids)s)
  AND NOT EXISTS (SELECT 1 FROM embedding_cache e
                  WHERE e.text_hash = c.content_hash AND e.model = %(model)s
                    AND e.input_type = 'document')
ORDER BY c.content_hash
"""

SAVE = """
INSERT INTO embedding_cache (text_hash, model, input_type, embedding)
VALUES (%s, %s, %s, %s::vector)
ON CONFLICT DO NOTHING
"""


def vector_text(vector):
    """A vector as pgvector's text form, '[0.1, -0.2, ...]'. Python only sends vectors;
    distances are worked out inside Postgres, so no adapter package is needed."""
    return str(list(vector))


def batches(chunks, max_texts=MAX_TEXTS, max_tokens=MAX_TOKENS):
    """Split (chunk id, token count) pairs into lists of ids, each one embedding request."""
    out, tokens = [], 0
    for chunk_id, count in chunks:
        if out and (len(out[-1]) >= max_texts or tokens + count > max_tokens):
            out.append([])
            tokens = 0
        if not out:
            out.append([])
        out[-1].append(chunk_id)
        tokens += count
    return out


def queue_embeds(conn, chunk_ids, limit=None):
    """Queue embed jobs for those of chunk_ids whose text isn't cached, one distinct text
    each, in batches. limit: queue at most this many jobs. Returns how many jobs."""
    rows = uncached(conn, chunk_ids)
    jobs = batches(sorted((chunk_id, tokens) for chunk_id, tokens, _, _ in rows))[:limit]
    for ids in jobs:
        enqueue(conn, "embed", HOST, {"chunk_ids": ids})
    return len(jobs)


def queue_version_embeds(conn, version_id):
    """Queue embed jobs for one version's chunks (both sizes). Returns how many jobs."""
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM chunks WHERE version_id = %s", (version_id,)).fetchall()]
    return queue_embeds(conn, ids)


def uncached(conn, chunk_ids):
    """(chunk id, token count, text hash, text) for each distinct text among chunk_ids
    that isn't cached yet."""
    return conn.execute(UNCACHED, {"ids": list(chunk_ids),
                                   "model": models.embed_model()}).fetchall()


def save_vectors(conn, hashes, vectors, input_type="document"):
    model = models.embed_model()
    with conn.cursor() as cur:
        cur.executemany(SAVE, [(h, model, input_type, vector_text(v))
                               for h, v in zip(hashes, vectors)])


# Current chunks whose text isn't cached and that no embed job has ever been given: one
# per distinct text. "Given" is by text, not chunk: a job lists one chunk per text, and the
# text's other chunks mustn't be queued again. Not "every chunk without a vector": a text
# whose job went dead would be queued again on every run (retry it from the DLQ instead).
MISSING = """
WITH given AS (
    SELECT DISTINCT c.content_hash
    FROM jobs j
    CROSS JOIN LATERAL jsonb_array_elements_text(j.payload -> 'chunk_ids') AS listed (id)
    JOIN chunks c ON c.id = listed.id::int
    WHERE j.kind = 'embed'
)
SELECT DISTINCT ON (c.content_hash) c.id
FROM chunks c JOIN current_versions v ON v.id = c.version_id
WHERE c.content_hash NOT IN (SELECT content_hash FROM given)
  AND NOT EXISTS (SELECT 1 FROM embedding_cache e
                  WHERE e.text_hash = c.content_hash AND e.model = %(model)s
                    AND e.input_type = 'document')
ORDER BY c.content_hash
"""


def queue_missing(conn, limit=None):
    """Queue embed jobs for current chunks never embedded; at most limit jobs if given.
    Returns how many jobs."""
    ids = [r[0] for r in conn.execute(MISSING, {"model": models.embed_model()}).fetchall()]
    return queue_embeds(conn, ids, limit)


def main():
    """`python -m scraper.embed`: embed every current chunk not embedded yet. Chunk jobs
    queue embeds for the chunks they store; this catches up the rest."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("--limit", type=int, help="queue at most N jobs (a trial run)")
    args = parser.parse_args()
    with connect() as conn:
        create_tables(conn)
        print(f"queued {queue_missing(conn, args.limit)} embed jobs")


if __name__ == "__main__":
    main()
