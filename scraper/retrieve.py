"""Hybrid retrieval: the chunks that best match a question, by keywords and by meaning.

Two ranked lists of chunks, fused by their ranks (reciprocal rank fusion, RRF):
- keyword side: Postgres full-text search over chunks (the search column), any of the
  question's words, ranked by ts_rank;
- vector side: the chunks whose vectors are nearest the question's (cosine distance),
  exact search over every candidate chunk.
Only current versions of pages not removed are searched, one chunk size at a time, and
not the testfaults site unless the site filter names it.

The question's vector comes from an embed_query job (the worker calls Voyage) and is
cached like a chunk's, under input_type 'query'; a question asked before queues nothing.

Run from the repo root: python -m scraper.retrieve "hard crack stage" [--site S] [--k 5]
"""
import argparse
import hashlib
import time

from psycopg.rows import dict_row

from scraper import models
from scraper.db import connect, create_tables
from scraper.queue import enqueue

QUERY_HOST = "voyage:interactive"  # not voyage:bulk: a question never waits behind a backlog
QUERY_PRIORITY = 10  # claimed before bulk jobs (priority 0)
QUERY_WAIT = 30  # seconds to wait for a worker to embed the question
POLL_EVERY = 0.1  # seconds between looks at the job's row
CANDIDATES = 50  # chunks taken from each side before fusing
RRF_K = 60  # the usual RRF constant: damps the difference between the top few ranks
EXCLUDED_SITE = "testfaults"  # our test server's pages: searched only when named


class QueryNotEmbedded(Exception):
    """The question's vector isn't ready: its job went dead, or no worker did it in time."""


def question_hash(question):
    """The question's cache key. Spacing doesn't make a new question."""
    return hashlib.sha256(" ".join(question.split()).encode("utf-8")).hexdigest()


def is_cached(conn, text_hash):
    return conn.execute(
        "SELECT 1 FROM embedding_cache WHERE text_hash = %s AND model = %s"
        " AND input_type = 'query'", (text_hash, models.embed_model())).fetchone() is not None


def queue_question(conn, question):
    """Queue an embed_query job for the question, unless its vector is cached.
    Returns the job's id, or None if nothing was queued."""
    if is_cached(conn, question_hash(question)):
        return None
    return enqueue(conn, "embed_query", QUERY_HOST, {"text": question}, QUERY_PRIORITY)


def wait_for(conn, job_id, timeout=QUERY_WAIT):
    """Poll the job's row until it's done. Raises QueryNotEmbedded if it went dead or
    timeout seconds passed."""
    deadline = time.monotonic() + timeout
    while True:
        kind, status, error = conn.execute(
            "SELECT kind, status, last_error FROM jobs WHERE id = %s", (job_id,)).fetchone()
        if status == "done":
            return
        if status == "dead":
            raise QueryNotEmbedded(f"{kind} job {job_id} failed: {error}")
        if time.monotonic() >= deadline:
            raise QueryNotEmbedded(f"{kind} job {job_id} not done after {timeout:.0f} s")
        time.sleep(POLL_EVERY)


def embed_question(conn, question, timeout=QUERY_WAIT):
    """Make sure the question's vector is cached, waiting for a worker if need be."""
    job_id = queue_question(conn, question)
    if job_id is not None:
        wait_for(conn, job_id, timeout)


# The chunks a search may return. %(site)s NULL = every site but the excluded one.
CANDIDATE_FILTER = """
    c.setting = %(setting)s
    AND c.version_id IN (SELECT id FROM current_versions)
    AND c.page_id NOT IN (SELECT id FROM pages WHERE removed_at IS NOT NULL)
    AND (c.site = %(site)s OR (%(site)s::text IS NULL AND c.site <> %(excluded)s))
"""

# The keyword query matches any of the question's words (plainto_tsquery joins them with
# AND; we swap in OR): a whole question rarely has every word in one chunk. ts_rank then
# puts chunks with more matches first (heading path above text); normalization 1 divides
# by the log of the chunk's length, as Phase 1's /search does. It scores each chunk on its
# own, so a rare word ("toast") counts no more than a common one ("cook"): the vector side
# makes up for that.
HYBRID = f"""
WITH question AS (
    SELECT replace(plainto_tsquery('english', %(q)s)::text, ' & ', ' | ')::tsquery AS words,
           (SELECT embedding FROM embedding_cache
            WHERE text_hash = %(hash)s AND model = %(model)s AND input_type = 'query') AS vector
),
keyword AS (
    SELECT c.id, ts_rank(c.search, q.words, 1) AS keyword_score,
           row_number() OVER (ORDER BY ts_rank(c.search, q.words, 1) DESC, c.id) AS keyword_rank
    FROM chunks c, question q
    WHERE c.search @@ q.words AND {CANDIDATE_FILTER}
    ORDER BY keyword_rank LIMIT %(candidates)s
),
vector AS (
    SELECT c.id, e.embedding <=> q.vector AS distance,
           row_number() OVER (ORDER BY e.embedding <=> q.vector, c.id) AS vector_rank
    FROM chunks c
    JOIN embedding_cache e ON e.text_hash = c.content_hash AND e.model = %(model)s
                          AND e.input_type = 'document'
    CROSS JOIN question q
    WHERE q.vector IS NOT NULL AND {CANDIDATE_FILTER}
    ORDER BY vector_rank LIMIT %(candidates)s
)
SELECT c.id, c.page_id, c.source_url, c.site, c.document_version, c.heading_path, c.text,
       k.keyword_rank, k.keyword_score, v.vector_rank, v.distance,
       coalesce(1.0 / (%(rrf_k)s + k.keyword_rank), 0)
         + coalesce(1.0 / (%(rrf_k)s + v.vector_rank), 0) AS score
FROM keyword k
FULL JOIN vector v ON v.id = k.id
JOIN chunks c ON c.id = coalesce(k.id, v.id)
ORDER BY score DESC, c.id
"""


def hybrid(conn, question, site=None, k=5, setting="small", timeout=QUERY_WAIT):
    """The chunks matching the question, best first (up to 2 x CANDIDATES), and the first
    k distinct source URLs among them. Each chunk is a dict: its id, page_id, source_url,
    site, document_version, heading_path and text; keyword_rank/keyword_score and
    vector_rank/distance (None if that side didn't find it); and score, the fused one."""
    embed_question(conn, question, timeout)
    with conn.cursor(row_factory=dict_row) as cur:
        chunks = cur.execute(HYBRID, {
            "q": question, "hash": question_hash(question), "model": models.embed_model(),
            "setting": setting, "site": site, "excluded": EXCLUDED_SITE,
            "candidates": CANDIDATES, "rrf_k": RRF_K}).fetchall()
    urls = list(dict.fromkeys(c["source_url"] for c in chunks))[:k]
    return chunks, urls


def main():
    """`python -m scraper.retrieve "question"`: print the best chunks and source URLs.
    Needs a worker running, to embed a question not asked before."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("question")
    parser.add_argument("--site", help="search this site only")
    parser.add_argument("--k", type=int, default=5, help="distinct source URLs to list")
    parser.add_argument("--setting", default="small", choices=["small", "large"])
    parser.add_argument("--show", type=int, default=10, help="chunks to print")
    args = parser.parse_args()
    with connect() as conn:
        create_tables(conn)
        started = time.monotonic()
        embed_question(conn, args.question)
        embedded = time.monotonic()
        chunks, urls = hybrid(conn, args.question, args.site, args.k, args.setting)
        done = time.monotonic()
    print(f"question embedded in {embedded - started:.2f} s, search {done - embedded:.3f} s")
    print(f"{'score':>7} {'kw':>4} {'vec':>4}  heading path")
    for c in chunks[:args.show]:
        print(f"{c['score']:7.4f} {c['keyword_rank'] or '-':>4} {c['vector_rank'] or '-':>4}"
              f"  {c['heading_path']}")
    print("\nsource URLs:")
    for n, url in enumerate(urls, 1):
        print(f"{n}. {url}")


if __name__ == "__main__":
    main()
